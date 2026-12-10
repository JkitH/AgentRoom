#!/bin/zsh
# Run ON HOST_SSH over a normal ssh login (your own password), started by AgentRoom's 「登入」 button on the host's line:
#   ssh -t you@host '~/.agentroom-remote/login.sh antigravity'
# AgentRoom reaches the host's agents through SSH, where macOS keeps the login keychain locked, so the
# logins must be ones an SSH session can read: Claude gets a long-lived subscription token
# (`claude setup-token`) that the gate hands to it; Antigravity (agy) falls back to its own token file.
set -u
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
BASE=~/.agentroom-remote

case "${1:-}" in
  claude)
    echo "在主機上登入 Claude（用你的 Claude 訂閱）："
    echo "  1. 下面會出現一個網址：複製到瀏覽器打開，登入並授權。"
    echo "  2. 把網頁給的授權碼貼回這裡。"
    echo "  3. 最後會印出一串 sk-ant-oat 開頭的 token，把它整串複製起來。"
    echo
    claude setup-token || { echo "沒有完成登入。"; exit 1; }
    echo
    read -rs "tok?把剛剛那串 token 貼上（畫面不會顯示），按 Enter："
    echo
    tok="${tok//[[:space:]]/}"
    if [[ "$tok" != sk-ant-* ]]; then
      echo "看起來不是 token（應該是 sk-ant- 開頭），沒有存。可以再按一次「登入」。"
      exit 1
    fi
    umask 077
    printf '%s' "$tok" > $BASE/claude-token
    chmod 600 $BASE/claude-token
    echo "存好了，試跑一次確認…"
    if (cd /tmp && CLAUDE_CODE_OAUTH_TOKEN="$tok" claude -p --model haiku "只回覆 OK 兩個字母" 2>&1) | grep -q "OK"; then
      echo "好了。回 AgentRoom 按「重新檢查」，主機上的專案就能用 Claude。這個視窗可以關掉。"
    else
      echo "試跑沒成功，token 可能貼錯了；可以再按一次「登入」重來。"
    fi
    ;;
  codex)
    exec /usr/bin/python3 -B "$BASE/codex_cli.py" --device-auth
    ;;
  antigravity|gemini)
    echo "在主機上登入 Antigravity：照畫面用你的 Google 帳號登入。"
    echo "登入完成、看到輸入框後，輸入 /quit 離開，再回 AgentRoom 按「重新檢查」。"
    echo
    cd ~ && agy
    ;;
  *)
    echo "usage: login.sh claude|antigravity|codex"
    exit 2
    ;;
esac
