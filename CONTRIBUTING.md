# 参与开发

使用 Python 3.10 或更新版本。准备 FFmpeg 与 ffprobe，Node.js 用于模拟宿主消息。Windows 桌面适配可单独测试。

```sh
python -X utf8 -B tests/run_all.py
python -X utf8 -B inkstage.py init ../inkstage-demo --demo
python -X utf8 -B inkstage.py -p ../inkstage-demo serve --open
```

请说明如何复现、修改前后有什么区别、运行了哪些测试。新测试使用临时目录。核心保持 Python 标准库实现。涉及导入、导出和并发写入的改动需覆盖取消、失败回滚或冲突处理。界面改动请核对深浅主题、键盘操作和窄屏。

只提交有权公开的合成用例或自制素材。不要附带创作者原稿、私人路径、真实项目、会话信息和模型密钥。
