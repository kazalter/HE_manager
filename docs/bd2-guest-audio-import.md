# 有缘之客本地音频导入

运行 `scripts/import_bd2_guest_audio.py`，可以给已有的预览场景添加自制或获许可的 Ogg 语音和音效。参数依次是 HE Manager 后端读取的 BD2 资源库根目录和单场景 JSON 清单。Windows 和 Linux 可使用同一份清单。

```powershell
python scripts/import_bd2_guest_audio.py 'D:\BD2Library' 'D:\AudioImport\manifest.json'
```

```bash
python3 scripts/import_bd2_guest_audio.py /path/to/bd2-library /path/to/audio-import/manifest.json
```

## 清单

将 Ogg 放在清单旁边或其子目录。将示例的场景 ID、事件名和来源信息换为实际值。事件名使用预览配置里该动作解析后的键，留意按目标区编号的事件后缀。语音语言用 `ja-JP` 或 `ko-KR`，音效用 JSON 的 `null`。可用 PowerShell 的 `Get-FileHash -Algorithm SHA256 ./tap.ogg` 取得哈希，填入小写十六进制值。

```json
{
  "schemaVersion": 1,
  "sceneId": "illust_dating999",
  "clips": [
    {
      "event": "example/tap",
      "language": "ja-JP",
      "file": "tap.ogg",
      "sourceEntry": "tap-ja-v1",
      "sourceVersion": "original-recording-1",
      "sha256": "<文件的 64 位小写十六进制 SHA-256>"
    }
  ]
}
```

同一事件的每种语言可各登记一次。事件可选 `loop` 布尔值，同一事件的各语言声明须一致。播放器只在支持循环的交互阶段应用循环设置。单个动作优先匹配当前选择的语言。日语缺失时选该动作的韩语或原配置的默认条目。

脚本先校验整份清单，再将 Ogg 按 SHA-256 写入 `preview/guest-audio/`，最后原子替换 `preview/guest-audio-imports/<场景 ID>.json`。文件名、语言、来源版本、来源条目和哈希保存在补充映射中。每次运行提交该场景的完整补充清单。后端读取场景时合并现有本地 Ogg 的映射，公开资源同步可独立更新基础场景配置。导入后如浏览器仍在使用旧配置，可强制刷新页面。

中文字幕仍由 `preview/guest-subtitles/<场景 ID>.json` 提供，以语音文件 SHA-256 为键，默认关闭。仅为已核对原文与该语音文件对应的条目写入中文字幕。

## Windows 核对记录

- 客户端实机设置显示 `v2.40.16 (FHD-817:831)`、简体中文文本和日语语音。Windows 本机配置记录资源目录版本 `HD/20261202213817`、游戏数据版本 `20261204161831`，声音目录记录 `20261202123633`（`StandaloneWindows64`）。本地日语语音缓存已存在。已安装目录含第三方插件。
- HE Manager 代码中，原地长按从按下开始计时，拖动长按在目标区变化时重新计时。拖动目标用被拖骨骼上的区域与目标区做相交测试。自动完成或松手结算取决于触点配置。14 CSS 像素是网页对原地触屏长按的容差。
- 本地 Chrome 使用正式页面、后端预览路由和自制场景。鼠标提前松手播放缺日语时的韩语，达标时在松手前播放日语，循环在达标时停止，切场景停止旧语音。模拟触屏移动 9 CSS 像素后仍完成长按。Web Audio 起停用 `performance.now()` 记录，单位为毫秒。
- 四个指定触点已从本机 prefab、程序集和原版触点表交叉核实。场景 23 线上已有日语、韩语和点击音效。场景 21 的两个循环音效在独立 FMOD 运行时未观察到音频通道，网页按原版触点的停声条件处理。现有日语和音效的文件缺口、字幕依据与网页实测范围见[Windows 离线核对](bd2-guest-windows-offline-check.md)。
