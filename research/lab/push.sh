#!/bin/bash
# usage: push.sh "message"  (commits staged changes and pushes from the shallow clone)
set -e; cd /home/claude/pead-scanner
git commit -qm "$1

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014dAGczU9vLCHZHZsdrnUdM"
mine=$(git rev-parse HEAD)
for i in 1 2 3 4; do git fetch -q --depth 2 origin main && git reset -q --hard origin/main && git cherry-pick $mine >/dev/null && git push -q origin HEAD:main && echo pushed && exit 0; sleep 8; done
exit 1
