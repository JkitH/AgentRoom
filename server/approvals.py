"""A run-scoped permission inbox. Only pending requests retain full tool inputs."""
from concurrent.futures import Future
import threading
import time
import uuid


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
    return result


class RunApprovals:
    def __init__(self, project_id, run_id, agent, agent_instance, cwd, decisions, emit, lock=None):
        self.context = dict(project_id=project_id, run_id=run_id, agent=agent,
                            agent_instance=agent_instance, cwd=cwd)
        self.decisions = tuple(decisions)
        self.emit = emit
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

    def request(self, tool_name, operation_type, tool_input, description):
        """The adapter can await the future or multiplex it with other protocol traffic."""
        with self.lock:
            if self.closed or not self.decisions:
                raise DecisionError("本輪核准通道已關閉")
            aid = uuid.uuid4().hex
            record = dict(self.context, approval_id=aid, tool_name=tool_name, operation_type=operation_type,
                          tool_input=tool_input, description=description, supported_decisions=self.decisions,
                          created_at=int(time.time() * 1000), status="pending")
            self.records[aid] = record
            future = self.waiters[aid] = Future()
            if self.allow_run:
                future.set_result("allow_run")
            elif self.grants_in_flight:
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
                raise DecisionError("找不到這筆核准請求", 404)
            waiter = self.waiters.get(aid)
            if self.closed or waiter is None or waiter.done() or aid in self.deferred:
                raise DecisionError("這筆請求已處理或失效")
            if decision == "allow_run":
                self.grants_in_flight.add(aid)
            waiter.set_result(decision)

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
                self.allow_run = True
                self._settle_grant(aid, delivered=True)
            self._finish(aid, "denied" if decision == "deny" else "allowed", decision)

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
                self._finish(aid, status)
