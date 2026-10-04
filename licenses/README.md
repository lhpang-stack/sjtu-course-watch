# 第三方许可

`src/sjtu_course_watch/resources/web/opencc.js` 随包提供离线中文繁简转换。此目录保留其原始许可及第三方声明：

- `OpenCC-JS-MIT.txt`
- `OpenCC-Apache-2.0.txt`
- `OpenCC-Third-Party.txt`

独立客户端新增 Qt/PySide6、CTranslate2、SentencePiece 与离线模型，许可与源码来源见 `Desktop-Third-Party.txt`。Qt WebEngine 的第三方声明保存在 `QtWebEngine-Third-Party.txt`。

`scripts/build/collect_desktop_licenses.py` 将这些文件与 Python、PyInstaller 的许可，以及 pypinyin、NumPy、PyYAML 和 Python OpenCC 的随包许可一并放入发布包。模型的 README 与元数据保存在模型目录。此目录不表示项目自身已变更为某一开源许可证。
