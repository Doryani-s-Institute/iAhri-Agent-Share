# 工具入口

通过 ./tools/resolve-tool.ps1 -Name gh -Json 诊断项目路径、进程环境和用户 PATH。找到命令后再单独确认版本、权限和客户端重载。可选安装 gh、MyGo，后者使用 tools/mygo/mygo.cmd。项目 Node 固定在 tools/runtime/node，Python 解释器及依赖分别位于 tools/runtime/python、tools/poe-kit/servers 和 tools/video-tools/whisper-env。用 tools/setup/install.ps1 -Environment poe -Check -Deep 检查包归属和入口，视频将 poe 替换为 video。不要复制已有虚拟环境。

外部来源与版本见 deploy/pins.json、Python 锁和两份 npm 锁。浏览器渲染需要可用的 Chrome 或 Edge，指定了 Chrome 的脚本需安装 Chrome。MyGo 网页桌面模式需要 WebView2。外部工具按各自许可使用，原作者及其声明保留。审片工具参考 https://github.com/HeyDachui/ai-skills/tree/main/script-audio-video-review 。仓库搜索使用[内置批量工具](STASH.md)，只依赖 Python 标准库。
