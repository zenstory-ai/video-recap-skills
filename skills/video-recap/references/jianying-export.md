# 剪映 / CapCut 多轨草稿导出

用本机 Python、FFmpeg 和 ffprobe 将 `timeline.json` v3 转成桌面草稿。剪映里的修改不会回写时间线。重导自动避开同名工程。

```bash
python3 scripts/export_jianying.py timeline.json --out-dir out/jianying --name recap
python3 scripts/export_jianying.py timeline.json --out-dir out/jianying --audio-mode editable
```

## 画面与文字

- 视频保留源入出点和变速。先按 `crop` 裁切，再在裁后坐标系按 `canvas.viewport.fit` 和 `focus` 定位。主轨按帧确定总长。越界的音频、字幕和包装会被截短或跳过，查看返回的 `notes`，特别留意被截的对白或旁白。
- PNG 或透明视频叠层按 `rect` 换算位置。含 Alpha 的 MOV 默认按直通透明度处理，生成预乘 ProRes 4444 副本。已经预乘的请在该叠层写 `"alpha_mode": "premultiplied"`。独立的 `fade_in`、`fade_out` 和 `motion` 不映射。
- `kinetic` 输出可编辑花字，普通标题在上，章节卡编号在上。字幕按 UTF-16 范围写入原生白色文本，取 `subtitle_style.safe_y` 定位，保留标点，折行由剪映决定。交付前对照源对白、硬字幕和人物名，检查错词、重复和抢先显示。反应镜应跟随实际发声的音轨。

## 声音与素材

- 默认 `--audio-mode auto`。有 `mix.target_lufs` 或 `mix.true_peak_dbtp` 时调用 `render.py --audio-only` 生成整片 `master`，保留静音的原声、旁白、配乐、音效和闪避关键帧。剪映中改声时先关闭 master，再恢复需要的分轨。改动剪点后要重新检查混音同步。
- `--audio-mode editable` 直接播放分轨，不执行整片响度处理。`--audio-mode master` 强制生成混音。配乐循环会先用完指定入点之后的部分，再从头循环。
- 默认在 `Resources/local/` 按用途和路径去重，写入三份草稿 JSON 及素材 MD5。macOS 的 `--no-bundle-media` 使用独立文件克隆，跨卷等无法克隆时复制，避免桌面端外链离线。其他平台使用外部路径。混音与转换副本始终随稿。缺失素材时导出失败，暂存目录自动清理。

## 剪映导出后验收

打开、播放、保存重开，导出同帧率 MP4 和可用的 SRT。对照主画面检查裁切、首末帧和各段字幕，试听原声切换、闪避和片尾。

```bash
python3 scripts/export_jianying.py timeline.json --check-export movie.mp4 \
  --master-wav out/jianying/recap/Resources/local/audio/master.wav
```

无混音时省略 `--master-wav`，仅核对帧率和帧数。附混音时额外抽测前 30 秒，检查双流 MP4 中 AAC 起始补偿。遇到 `aac_delay` 可重开复导，或加 `--repair-to aligned.mp4`。只有波形符合延后 2112 个采样的特征时才无重编码另存，复查通过才保留新文件。`frame_mismatch` 请核对帧率与片长后重导。`inconclusive` 需另行检查音轨，静音、短片或手动改混音会影响判断。

`--check-export` 不判断画面串镜。用 `check.py movie.mp4 --timeline timeline.json --probe media/probe.json --inspect-dir out/qa --out check.json` 查实际复导文件。按 `craft/pacing-and-story.md` 第 4 节复看橙框，确认后修时间线、重建草稿并复导对比。仅交草稿时说明未验证剪映实导。

协议来源和开源许可见 `jianying/SOURCE.md` 与 `jianying/LICENSE.duo-video`。
