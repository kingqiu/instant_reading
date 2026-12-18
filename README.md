# 轻阅 · Instant Reading

轻阅是一个在 Mac 上运行的 Obsidian 笔记库阅读器。在浏览器里找到文章，选中一句话写下想法。以后搜自己的批注，就能回到原文继续读。

[使用说明](docs/使用说明.md) · [开发记录](轻阅开发记录.md) · [验收与测试](docs/验收与测试.md)

![轻阅分栏界面。左边是文章列表，右边的绿色划线下方显示读者写下的想法。](docs/preview.png)

*截图来自独立的示例笔记库，文章和批注均为演示内容。*

## 可以做什么

| 使用场景 | 操作 |
| --- | --- |
| 找回读过的内容 | 按 `⌘ K` 搜标题、路径、Markdown 和 HTML 正文，也可以只搜标注或自己的想法。用方向键选中结果，回车打开。 |
| 记录一句话 | 在 Markdown、HTML 原版或纯文字中选中文字，点「划线」直接保存，或者点「写想法」。跨段选区保存为一条。 |
| 接着上次的位置读 | 刷新同一标签页后，左侧定位到原文章，右侧恢复阅读位置。也可在 Markdown 目录中手动记下续读位置。 |
| 对照原文和译文 | 同一篇文章有匹配的原译稿时，点「对照」并排阅读。两侧可分别标注，支持按段落线索联动或手动对齐。 |
| 精简笔记列表 | 在条目「…」中收起单份或所在目录。默认包含子目录，确认前可调整范围。收起后仍可搜索、加星标和打开。 |
| 看 PDF 和图片 | 在浏览器里预览 PDF、浏览图集。全库搜索按文件名和路径匹配这两类资料。 |

## 在 Mac 上启动

需要本机可读的 Obsidian 笔记库、Python 3.9 或更高版本和现代浏览器。基础阅读、搜索和标注使用 Python 标准库与随附的前端资源，无需 API Key、Node.js 或云端服务。

先用 Obsidian 打开一次要阅读的库，让它登记在这台 Mac 上。使用同步盘时，请确保笔记已经下载到本机。建议用一个测试库熟悉保存行为。

```bash
git clone https://github.com/kingqiu/instant_reading.git
cd instant_reading
python3 -B configure.py
python3 -B launch.py
```

运行 `configure.py` 时，按提示输入笔记库编号并回车。`launch.py` 会打开默认浏览器并完成首次连接。换浏览器配置或清除网站数据后，请再用启动器连接一次。

启动器和登录项默认使用 Apple Silicon 上的 `/opt/homebrew/bin/python3`。该路径可用时，可以直接双击 [打开轻阅.command](打开轻阅.command)。其他 Python 安装路径可用上面的手动启动命令。想要 Finder 应用图标，可在仓库根目录从[启动器源码](打开轻阅.applescript)生成本机应用。

```bash
osacompile -o 打开轻阅.app 打开轻阅.applescript
```

### 登录后自动启动（可选）

手动模式约一小时无访问后退出。希望关闭浏览器后继续运行，可以先保存所有草稿，在顶栏「…」中点「退出本地服务」，再执行下面两行。

```bash
/opt/homebrew/bin/python3 -B -E -s background.py enable
./打开轻阅.command
```

以后登录当前 Mac 账户时，系统会在后台启动轻阅，无需保持终端或 Obsidian 打开。用连接过的浏览器访问 [http://127.0.0.1:17839/](http://127.0.0.1:17839/) 即可。笔记库稍晚就绪时，常驻服务会自动重试。

- 临时暂停可在「…」中点「暂时停止服务」。下次登录或使用启动器时恢复。
- 查看登录项可执行 `python3 -B background.py status`。取消自启并停止服务可执行 `python3 -B background.py disable`。
- 移动项目目录或改用另一个笔记库前，请先停止原服务。移动后重新启用登录项，换库则重新运行 `configure.py`。

## 文件会保存在哪里

| 内容 | 保存行为 |
| --- | --- |
| 划线与想法 | 按来源文件版本写入 `Learning/reading-notes/年/月/` 下的 Markdown 阅读记录，同步维护该目录树根部的 `.reading-index.json`。兼容的 Reading Capture（知见录）记录会继续追加，文章原文保持不变。 |
| 编辑 Markdown | 点「保存」或按 `⌘ S` 后写回源文件。检测到外部更改时停止写入。刷新或关闭页面前请保存草稿。 |
| 备份和本机设置 | 存放在 `~/Library/Application Support/轻阅/`，包括保存前备份、所选库、按库区分的浏览偏好与连接凭据。请勿分享这个目录或带有连接凭据的启动链接。 |
| 阅读习惯 | 最近打开、星标、续读位置和界面偏好保存在当前浏览器。 |

轻阅只监听本机回环地址。索引在内存中建立。HTML 采用静态预览，网页脚本和远程资源受限，依赖 JavaScript 的页面可能缺少内容。部分自动分类、原译识别与图集归组依赖 `Learning/web/` 等目录约定，可在[使用说明](docs/使用说明.md)中查看。

### 可选的配套会议纪要

普通 HTML 用于阅读。配套会议纪要支持从 HTML 编辑入口同步保存同名 Markdown 和 HTML，默认关闭。该功能需要另行安装兼容的本地 `meeting-minutes` 渲染器和它的 Python 依赖。仓库保留了[编辑接口](minutes.py)和[配套文件校验](minutes_worker.py)，不包含外部渲染器或任何实际纪要。具体配置见[使用说明](docs/使用说明.md#配套会议纪要)。

## 开发和验证

```bash
python3 -B -m unittest discover -s tests -v
```

测试使用临时笔记库。浏览器测试方法及已验证范围见[验收与测试](docs/验收与测试.md)。服务入口是 [server.py](server.py)，索引与检索见 [library.py](library.py) 和 [retrieval.py](retrieval.py)，划线保存见 [capture.py](capture.py)，本地文件操作见 [storage.py](storage.py)。界面代码位于 [web](web/)。

前端内含 Marked 18.4.0，保留其[第三方许可说明](web/vendor/marked.LICENSE)。
