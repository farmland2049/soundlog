#!/bin/bash
# Read only. Each module owns its own data location.
cd "$(dirname "$0")" || exit 1
echo "Farm One Day · 本机数据位置"
echo "只检查目录和候选文件大小，不复制或移动资料。"
result=0
for tool in "scripts/fod_storage.py" "../../05-日常工具/farmersmemory/运行环境/统一归档中心/fod_storage.py" "../farmland/program/fod_storage.py"; do
    echo
    /usr/bin/python3 -B "$tool" inspect || result=1
done
echo
echo "这里只统计模块管理的数据，不包括外部文献、工作日志、程序和模型。"
if [[ -t 0 ]]; then read -r -p "按回车键退出。"; fi
exit "$result"
