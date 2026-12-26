#!/usr/bin/env bash
set -uo pipefail

# 切换到项目根目录
cd "$(dirname "$0")/.."

DATA_ROOT="$(python3 scripts/fod_storage.py show)" || exit 1
INBOX_DIR="$DATA_ROOT/录音/待处理"
ARCHIVE_DIR="$DATA_ROOT/录音/已归档"
RAW_OUTPUT_DIR="$DATA_ROOT/产出/运行历史"
LLM_OUTPUT_DIR="$DATA_ROOT/产出/大模型分析素材"

is_mock=0
is_dry_run=0
legacy_scenes=0
defer_day_archive=0
extra_params=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        --mock)
            is_mock=1
            extra_params+=("--param" "engines=mock")
            shift
            ;;
        --dry-run)
            is_dry_run=1
            shift
            ;;
        --legacy-scenes)
            legacy_scenes=1
            shift
            ;;
        --defer-day-archive)
            defer_day_archive=1
            shift
            ;;
        --help|-h)
            echo "用法: $0 [--mock] [--dry-run] [--param key=value ...]"
            echo ""
            echo "说明:"
            echo "  检查 录音/待处理/ 目录，如果有待处理录音文件则逐一调用 SoundlogCLI 处理。"
            echo "  处理成功后自动将源文件移动到 录音/已归档/ 目录，并将录音证据按天归档至 产出/每日录音归档/。"
            echo ""
            echo "选项:"
            echo "  --mock      开启 Mock 假引擎模式（仅校验格式与时长，快速验证流程）"
            echo "  --dry-run   仅检查并列出待处理文件，不实际启动处理"
            echo "  --param ... 传递给 SoundlogCLI process 的附加参数"
            exit 0
            ;;
        *)
            extra_params+=("$1")
            shift
            ;;
    esac
done

mkdir -p "$INBOX_DIR" "$ARCHIVE_DIR" "$RAW_OUTPUT_DIR"
if [[ $legacy_scenes -eq 1 ]]; then
    mkdir -p "$LLM_OUTPUT_DIR"
fi

# 扫描待处理音频文件
audio_files=()
while IFS= read -r -d '' f; do
    audio_files+=("$f")
done < <(find "$INBOX_DIR" -maxdepth 1 -type f \( -iname "*.mp3" -o -iname "*.wav" -o -iname "*.m4a" -o -iname "*.aac" -o -iname "*.flac" \) -print0 | sort -z)

total_count=${#audio_files[@]}

if [[ $total_count -eq 0 ]]; then
    echo "=================================================="
    echo "【Soundlog 录音消费流水线】"
    echo "状态：未发现待处理的录音文件。"
    echo "收件箱目录：$INBOX_DIR/"
    echo "提示：请将待分析录音（文件名为 14 位时间戳，如 20261110190000.mp3）放入上述目录后重新运行本脚本。"
    echo "=================================================="
    exit 0
fi

echo "=================================================="
echo "【Soundlog 录音消费流水线】"
echo "发现待处理录音文件共 $total_count 个："
for idx in "${!audio_files[@]}"; do
    echo "  $((idx+1)). $(basename "${audio_files[$idx]}")"
done
echo "=================================================="

if [[ $is_dry_run -eq 1 ]]; then
    echo "[dry-run] 模式已开启，不执行实际分析。退出。"
    exit 0
fi

success_count=0
failure_count=0
skipped_count=0
aggregate_failed=0

for idx in "${!audio_files[@]}"; do
    file="${audio_files[$idx]}"
    filename=$(basename "$file")
    base_name="${filename%.*}"
    current_num=$((idx+1))

    echo ""
    echo "--------------------------------------------------"
    echo "[$current_num/$total_count] 正在处理: $filename"
    echo "--------------------------------------------------"

    # 校验 14 位时间戳命名规范
    if ! [[ "$base_name" =~ ^[0-9]{14}$ ]]; then
        echo "[跳过] 文件名 \"$filename\" 不符合 14 位时间戳规范 (YYYYMMDDHHmmss.扩展名)。"
        echo "       项目按绝对时间轴映射，文件名代表起始录音时间。"
        echo "       请重命名后再次处理，原文件暂留于 $INBOX_DIR/。"
        skipped_count=$((skipped_count + 1))
        continue
    fi

    # Never overwrite an existing original, even when bytes might be identical.
    if [[ -e "$ARCHIVE_DIR/$filename" || -L "$ARCHIVE_DIR/$filename" ]]; then
        echo "[失败] 归档目标已存在，源文件保留: $ARCHIVE_DIR/$filename"
        failure_count=$((failure_count + 1))
        continue
    fi

    run_dir="$RAW_OUTPUT_DIR/$base_name"
    mkdir -p "$run_dir"

    cli_cmd=()
    if [[ -x ".build/release/SoundlogCLI" ]]; then
        cli_cmd=(".build/release/SoundlogCLI")
    elif [[ -x ".build/debug/SoundlogCLI" ]]; then
        cli_cmd=(".build/debug/SoundlogCLI")
    else
        cli_cmd=(swift run SoundlogCLI)
    fi

    cmd=("${cli_cmd[@]}" process --input "$file" --output-dir "$RAW_OUTPUT_DIR" --run-dir "$run_dir")
    if [[ ${#extra_params[@]} -gt 0 ]]; then
        cmd+=("${extra_params[@]}")
    fi

    echo "执行分析: ${cmd[*]}"
    if "${cmd[@]}"; then
        echo "[成功] $filename 核心三类分析与对齐完成。"

        # 查找该文件在 run_dir 下的产物目录 (hash-filename)
        file_out=$(find "$run_dir" -maxdepth 1 -mindepth 1 -type d -name "*-${filename}" | head -n 1)
        if [[ -z "$file_out" || ! -d "$file_out" ]]; then
            echo "[失败] 未定位到产物子目录: $run_dir/*-$filename"
            failure_count=$((failure_count + 1))
            continue
        fi
        if [[ $legacy_scenes -eq 1 ]]; then
            echo "生成大模型分析素材..."
            if ! python3 scripts/prepare_llm_material.py "$file_out" "$LLM_OUTPUT_DIR" "$base_name"; then
                echo "[失败] 素材生成失败，源文件保留在待处理箱。"
                failure_count=$((failure_count + 1))
                continue
            fi
        fi

        # Same-filesystem hard-link then unlink: create-only, no clobber, no copy.
        # On failure leave the source intact and report failure; never force replace.
        if ! python3 - "$file" "$ARCHIVE_DIR/$filename" <<'PYARCHIVE'
import os
from pathlib import Path
import sys
source, target = map(Path, sys.argv[1:])
try:
    os.link(source, target, follow_symlinks=False)
    source.unlink()
except OSError as exc:
    print('归档失败，未覆盖已有文件: ' + str(exc), file=sys.stderr)
    sys.exit(1)
PYARCHIVE
        then
            failure_count=$((failure_count + 1))
            continue
        fi
        echo "[归档] 源录音已移动至: $ARCHIVE_DIR/${filename} (供后续决定是否删除)"
        if ! python3 -B scripts/soundlog_windows.py --compact-run "$file_out"; then
            echo "[提醒] 声学明细压缩未完成，保留原文件，继续归档。" >&2
        fi
        success_count=$((success_count + 1))
    else
        echo "[失败] ${filename} 处理未完全成功（退出码 $?）。"
        echo "       源文件保留在 ${INBOX_DIR}/ 中供检查或重试。"
        failure_count=$((failure_count + 1))
    fi
done

if [[ $success_count -gt 0 && $legacy_scenes -eq 1 ]]; then
    echo ""
    echo "=================================================="
    echo "更新跨文件按天聚合场景库 (scripts/build_daily_scenes.py)..."
    if ! python3 scripts/build_daily_scenes.py; then
        echo "[失败] 每日素材未完整生成；底层产物与已归档原音仍保留。"
        aggregate_failed=1
    fi
    echo "=================================================="
elif [[ $legacy_scenes -eq 0 && $defer_day_archive -eq 0 ]]; then
    if ! python3 scripts/soundlog_pipeline.py archive; then
        aggregate_failed=1
    fi
fi

echo ""
echo "=================================================="
echo "【处理总结】"
echo "  总待处理数: $total_count"
echo "  成功归档数: $success_count"
echo "  处理失败数: $failure_count"
echo "  跳过规范数: $skipped_count"
echo "  每日录音归档: 产出/每日录音归档/"
echo "  归档源文件目录: $ARCHIVE_DIR/"
echo "=================================================="

if [[ $failure_count -gt 0 || $skipped_count -gt 0 || $aggregate_failed -gt 0 ]]; then
    exit 1
fi
exit 0
