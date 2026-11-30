#!/bin/sh
set -eu

workspace=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve().parent)' "$0")

if [ -n "${AOYING_INVESTOR_HOME-}" ]; then
    AOYING_INVESTOR_HOME=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).expanduser().resolve())' \
        "$AOYING_INVESTOR_HOME")
    export AOYING_INVESTOR_HOME
fi

case "${1-}" in
    init|doctor|profile|status|search|show|sync|market|alerts|import|claim)
        exec python3 "$workspace/desk.py" "$@"
        ;;
    codex)
        shift
        ;;
    opencode)
        shift
        if ! command -v opencode >/dev/null 2>&1; then
            printf '%s\n' '请先安装 OpenCode CLI，参见 https://opencode.ai/docs/' >&2
            exit 127
        fi
        cd "$workspace"
        exec opencode run --agent aoying-investor "$@"
        ;;
    -h|--help)
        cat <<'HELP'
用法
  aoying-investor                         打开独立 Codex 会话
  aoying-investor init                    初始化本机数据目录
  aoying-investor codex [参数]             打开 Codex 会话或调用 codex exec
  aoying-investor opencode [参数] '任务'    运行 OpenCode 投资代理
  aoying-investor doctor                  检查本机环境
  aoying-investor profile                 查看本地投资画像
  aoying-investor status                  查看档案和采集状态
  aoying-investor search 关键词            查找原文出处
  aoying-investor show 记录ID               阅读原文
  aoying-investor sync                    获取快讯及已配置的 X 增量
  aoying-investor market                  查询已配置市场的行情
  aoying-investor alerts                  查看已登记的建议
  aoying-investor import 文件              导入本地 JSONL 证据
  aoying-investor claim 文件               复核并登记建议
HELP
        exit 0
        ;;
esac

role_config=$(python3 -c 'import json, sys; print(json.dumps(sys.argv[1], ensure_ascii=False))' \
    "$workspace/.codex/agents/aoying-investor.toml")

exec codex --search --enable multi_agent -C "$workspace" \
    -c "agents.aoying_investor.config_file=$role_config" \
    -c 'features.memories=false' "$@"
