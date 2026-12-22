"""A run-scoped permission inbox. Only pending requests retain full tool inputs."""
from concurrent.futures import Future
import threading
import time
import uuid

from agent_capabilities import AUTO_OPERATIONS


class DecisionError(ValueError):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def summary(record):
    result = {k: v for k, v in record.items() if k not in ("tool_input", "description", "supported_decisions")}
    if record["operation_type"] in ("read", "write", "edit"):
        path = record.get("tool_input", {}).get("file_path")
        if isinstance(path, str):
            result["target"] = path
    inputs = record.get("tool_input", {})
    if record["operation_type"] == "file_change" and inputs.get("changes"):
        changes = inputs["changes"]
        result["target"] = changes[0]["path"] if len(changes) == 1 else f'{len(changes)} 個檔案'
    if record["operation_type"] == "network" and inputs.get("networkApprovalContext"):
        dest = inputs["networkApprovalContext"]
        result["target"] = f'{dest["protocol"]} · {dest["host"]}' + (f' · {dest["port"]}' if dest.get("port") else "")
    if record["operation_type"] == "permissions" and inputs.get("permissions"):
        profile = inputs["permissions"]
        scopes = ["檔案系統"] if profile.get("fileSystem") else []
        if (profile.get("network") or {}).get("enabled"):
            scopes.append("網路")
        result["target"] = "、".join(scopes)
    return result


class RunApprovals:
    def __init__(self, project_id, run_id, agent, agent_instance, cwd, decisions, emit, lock=None,
                 policy_revision=None):
        self.context = dict(project_id=project_id, run_id=run_id, agent=agent,
                            agent_instance=agent_instance, cwd=cwd)
        self.decisions = tuple(decisions)
        self.emit = emit
        self.policy_revision = policy_revision
        self.lock = lock or threading.RLock()
        self.records = {}
        self.waiters = {}
        self.allow_run = False
        self.grants_in_flight = set()
        self.deferred = {}
        self.closed = False

    def snapshot(self):
        with self.lock:
            # A reconnect can race with a large response still draining to stdin.
            return [dict(summary(record), status="responding")
                    if aid in self.deferred or (aid in self.waiters and self.waiters[aid].done()) else record
                    for aid, record in self.records.items()]

    def request(self, tool_name, operation_type, tool_input, description, *, decisions=None, scope=None, native=None,
                require_confirmation=False):
        """The adapter can await the future or multiplex it with other protocol traffic."""
        with self.lock:
            choices = self.decisions if decisions is None else tuple(decisions)
            if self.closed or not choices or not set(choices).issubset(self.decisions):
                raise DecisionError("這件事已經過期，不用再按。")
            aid = uuid.uuid4().hex
            record = dict(self.context, approval_id=aid, tool_name=tool_name, operation_type=operation_type,
                          tool_input=tool_input, description=description, supported_decisions=choices,
                          created_at=int(time.time() * 1000), status="pending")
            if scope:
                record["scope"] = scope
            if native:
                record["native"] = native
            self.records[aid] = record
            future = self.waiters[aid] = Future()
            eligible = "allow_run" in choices and not require_confirmation
            # Manual grants retain their original semantics, including delivery
            # races. Never turn a policy decision into a grant for the whole run.
            if (eligible and "allow_once" in choices and self.policy_revision
                    and not self.allow_run and not self.grants_in_flight
                    and operation_type in AUTO_OPERATIONS.get(record["agent"], ())):
                revision = self.policy_revision()
                if revision:
                    record.update(decision_source="project_policy", policy_revision=revision)
                    future.set_result("allow_once")
                    self.emit("approval_responding", dict(summary(record), status="responding"))
                    return aid, future
            if self.allow_run and eligible:
                future.set_result("allow_run")
            elif self.grants_in_flight and eligible:
                # Only grants chosen before this request may cover it.
                self.deferred[aid] = self.grants_in_flight.copy()
            else:
                self.emit("approval_requested", record)
                return aid, future
            self.emit("approval_responding", dict(summary(record), status="responding"))
            return aid, future

    def decide(self, aid, decision):
        with self.lock:
            if decision not in self.decisions:
                raise DecisionError("不支援這個核准選項", 400)
            if aid not in self.records:
                raise DecisionError("這件事已經過期，不用再按。", 404)
            waiter = self.waiters.get(aid)
            if self.closed or waiter is None or waiter.done() or aid in self.deferred:
                raise DecisionError("這筆請求已處理或失效")
            if decision not in self.records[aid]["supported_decisions"]:
                raise DecisionError("這筆請求不支援此選項", 400)
            if decision == "allow_run":
                self.grants_in_flight.add(aid)
            self.records[aid]["decision_source"] = "manual"
            waiter.set_result(decision)
            if self.context.get("remote_target"):
                try:
                    self.emit("approval_responding", dict(summary(self.records[aid]), status="responding"))
                except OSError:
                    # The SSH writer takes this same lock before using the future.
                    self.close()
                    raise DecisionError("沒辦法存下你的決定，所以先停下來了。請看一下磁碟還有沒有空間。") from None

    def _finish(self, aid, status, decision=None):
        record = summary(self.records[aid])
        record.update(status=status, decision=decision)
        self.records[aid] = record
        waiter = self.waiters.pop(aid)
        if not waiter.done():
            waiter.cancel()
        self.emit("approval_resolved" if decision else "approval_cancelled", record)

    def _settle_grant(self, source, delivered):
        if source not in self.grants_in_flight:
            return
        self.grants_in_flight.remove(source)
        for aid, grants in list(self.deferred.items()):
            if source not in grants:
                continue
            grants.remove(source)
            if delivered:
                del self.deferred[aid]
                self.waiters[aid].set_result("allow_run")
            elif not grants:
                # Claude withdrew all eligible grants but still needs this decision.
                del self.deferred[aid]
                self.emit("approval_requested", self.records[aid])

    def delivered(self, aid):
        with self.lock:
            decision = self.waiters[aid].result(timeout=0)
            if decision == "allow_run":
                self.records[aid].setdefault("decision_source", "run")
                self.allow_run = True
                self._settle_grant(aid, delivered=True)
            self._finish(aid, "denied" if decision == "deny" else "allowed", decision)
            return self.records[aid]

    def tool_finished(self, aid, outcome):
        """Record the native item's result separately from delivery of its decision."""
        with self.lock:
            record = self.records[aid]
            if record["status"] in ("allowed", "denied"):
                if record["status"] == "denied":
                    outcome = "declined"
                record = self.records[aid] = dict(record, tool_outcome=outcome)
                self.emit("approval_resolved", record)

    def cancel(self, aid):
        with self.lock:
            if aid in self.waiters:
                self.deferred.pop(aid, None)
                self._finish(aid, "cancelled")
                self._settle_grant(aid, delivered=False)

    def close(self, status="expired"):
        with self.lock:
            self.closed = True
            self.allow_run = False
            self.grants_in_flight.clear()
            self.deferred.clear()
            for aid in list(self.waiters):
                uncertain = self.context.get("remote_target") and self.waiters[aid].done()
                self._finish(aid, "unknown" if uncertain else status)
