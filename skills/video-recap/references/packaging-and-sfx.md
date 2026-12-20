# 通用开源动态花字、Remotion 包装与音效规范

视觉包装与音效由数据驱动，所有运行时布局写入 `timeline.json`（`canvas`、`overlays[]`、`audio.sfx[]`、`subtitle_style`），供 `render.py` 渲染并由 `export_jianying.py` 导出。宣发标题与封面选帧写在 `PROMO.md`，不与渲染配置混用。

## 1. 通用开源动态花字原语（`kinetic`，默认主路径）

严格限定为通用开源原语（通用开源字体 + 避人脸/避底栏字幕/避原片台标热区自动定位，不做任何商业平台专属包装模板）：

```bash
python3 scripts/packaging.py kinetic timeline.json --items kinetic.json \
  [--plates-dir media/plates] [--font-file font.ttf] [--out timeline.json]
```

- `kind` 支持三类：`keyword_pop`（重点词高亮弹出）、`emphasis`（情绪短强调词/动态短标题）、`chapter_card`（章节标题卡/信息标签）；`kinetic.json` 条目支持可选 `avoid_rects` 避开原片烧字，并默认避让画面四角 5% 台标热区。
- 自动调用 `_vision.py` 检测人脸框并读取 `subtitle_style.safe_y` 选位，写入 `overlays[].kinetic`（含安全 `rect`、文案、配色与起止时间），`render.py` 直接叠加，`export_jianying.py` 同步映射为原生可编辑文字轨。

## 2. Remotion 动态叠加与静图兜底（按需）

需本机可用 `node`/`npx`（本地无头渲染，联网说明见 `references/remote-services.md`）：

```bash
python3 scripts/packaging.py remotion-init timeline.json --out-dir media/remotion \
  [--theme drama-recap] [--title "中文片名或主看点"] [--kicker "极简副标"] [--cards cards.json]

python3 scripts/packaging.py remotion-render media/remotion --timeline timeline.json \
  [--out-video media/plates/remotion_overlay.mov] [--codec prores|vp9] [--out timeline.json]
```

- `remotion-init` 自动读取 `timeline.json` 中由 `packaging.py kinetic` 写入的 `overlays[].kinetic` 透传至 `PackagingOverlay.tsx` 渲染流畅动效，产出透明视频以 `id: "remotion_packaging"` 写入 `overlays[]`；无 Node 环境时保留 `kinetic` 静态 PNG 或用 `packaging.py apply` 纯离线兜底。
- 可按影片气质直接微调 `src/PackagingOverlay.tsx` 的配色、字重与缓动；片头与章节卡片保持克制，不叠厚重黑底框。

## 3. 真实素材音效与防撞人声

音效一律使用真实音频素材（由用户本地目录提供），不手写合成波形：

```bash
python3 scripts/packaging.py place-sfx timeline.json --sfx sfx.json --out timeline.json
```

`place-sfx` 自动避开 `audio.narration` 与 `video[].keep_windows`；完成后用 `frames.py` 抽帧或 `check.py --inspect-dir` 的 `report.html` 核对排版与主体人脸无遮挡。
