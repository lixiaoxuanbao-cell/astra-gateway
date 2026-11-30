#!/bin/bash
# Claude Code 状态栏显示 - 增强版
# 显示：用户名、路径、git分支、上下文百分比、模型、时间、待办数

# 从标准输入读取 Claude Code 传递的 JSON 数据（如果有）
if [ -t 0 ]; then
    # 没有管道输入，使用默认值
    ctx=""
    model=""
    todo_count=0
else
    # 从 JSON 读取数据
    input=$(cat)
    ctx=$(echo "$input" | jq -r '.context_window.remaining_percentage // empty' 2>/dev/null)
    model=$(echo "$input" | jq -r '.model.display_name // empty' 2>/dev/null)
    # 尝试获取待办数量（从 session 数据）
    todo_count=0
fi

# 获取当前信息
user=$(whoami)
cwd=$(pwd | sed "s|$HOME|~|g")
branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo '')
dirty=$(git status --porcelain 2>/dev/null | wc -l | tr -d ' ')
time=$(date +%H:%M)

# 颜色定义
C='\033[38;2;23;146;153m'   # 青色 - 用户名
B='\033[38;2;30;102;245m'   # 蓝色 - 路径
G='\033[38;2;64;160;43m'    # 绿色 - 分支
Y='\033[38;2;223;142;29m'   # 黄色 - 状态/时间
M='\033[38;2;136;57;239m'   # 紫色 - 上下文
T='\033[38;2;76;79;105m'    # 灰色 - 模型
R='\033[0m'                  # 重置

# 打印状态栏（到 stderr 避免干扰正常输出）
>&2 echo ""
>&2 printf "${C}${user}${R}:${B}${cwd}${R}"

# Git 分支
if [ -n "$branch" ]; then
    >&2 printf " ${G}${branch}${R}"
    if [ "$dirty" -gt 0 ]; then
        >&2 printf "${Y}*${R}"
    fi
fi

# 上下文百分比
if [ -n "$ctx" ] && [ "$ctx" != "null" ]; then
    >&2 printf " ${M}ctx:${ctx}%%${R}"
fi

# 模型名称
if [ -n "$model" ] && [ "$model" != "null" ]; then
    >&2 printf " ${T}${model}${R}"
fi

# 时间
>&2 printf " ${Y}${time}${R}"

# 待办数量
if [ "$todo_count" -gt 0 ]; then
    >&2 printf " ${C}todos:${todo_count}${R}"
fi

>&2 echo ""
>&2 echo ""
