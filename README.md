# 循知 · 初中数学个性化作业平台

学生把一道题从错改到对，老师还能看出他第一遍卡在哪里吗？

我为华为 ICT 大赛开发了循知。它把首次作答和后续订正分开记录。学生可以按天练习、核对纸卷、查看知识导图。教师可以根据已发布的批改记录找出共性问题，生成一份巩固卷，确认后再发给学生。

[查看师生操作实录](docs/walkthrough.md) · [查看创作与测试过程](docs/creation.md)

![拍照组卷的内置样卷，左侧高亮原题，右侧对照纸面作答与计算值](docs/images/sample.png)

上图使用内置合成样卷。第一题的纸面答案是 `x = 3`，计算值是 `x = 4`。点击题号即可对照原卷，示例结果不会写入学习记录。

## 在 Windows 上运行

需要 Python 3.12 或更高版本。用 PowerShell 在仓库根目录运行以下命令。首次安装 Python 依赖需要联网。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r app\requirements-ict.txt
.\.venv\Scripts\python.exe -B -X utf8 app\demo.py
```

打开终端显示的 `http://127.0.0.1:端口/ict`。学生账号是 `student`，教师账号是 `teacher`，两者共用本轮随机生成的临时密码。可用普通窗口和 InPrivate 窗口分别登录。再次运行只需最后一条命令。

演示服务只监听本机。账号、班级和作答保存在本次运行的临时目录里，正常按 `Ctrl+C` 结束时清理。请只使用模拟材料。

## 试一遍从错答到巩固的过程

| 角色 | 操作 | 可以观察到的结果 |
| --- | --- | --- |
| 学生 | 打开「我的作业」中的「有理数加法 · 示例反馈」 | 示例学生把 −7＋12 写成了 −5，教师反馈提示先比较绝对值。 |
| 学生 | 打开「知识导图」，选择「定位证据星」 | 有理数运算被标记为需要巩固。 |
| 教师 | 进入「错题巩固」，点击「一键生卷」 | 生成两道数值填空题的草稿，此时学生还收不到新任务。 |
| 教师 → 学生 | 教师核对内容和接收人后点「确认上传」，学生刷新「我的作业」 | 学生端出现新的错题巩固卷。 |

![教师查看已发布反馈对应的有理数运算错题分布](docs/images/remedial.png)

示例班只有一名合成学生。图中 1 / 1 指该知识点有错答的学生数占已评分学生数的比例。

## 公开版范围

- 提供 Python 服务、SQLite 数据层、浏览器界面、知识导图组件源码、练习与组卷逻辑。Windows 本地密钥由 DPAPI 保护。
- 题库包含 62 道 AI 辅助自编的练习题，覆盖有理数运算、去括号、合并同类项、等式两边同加减、系数化为 1、代入检验。演示中的审定标记和批改记录均为测试数据。
- 每日练习、师生作业、错题巩固和内置样卷无需 API Key。识别新照片需要另配本机视觉模型。仓库保留 AgentArts 接口代码，演示不连接比赛云环境。
- 不包含真实账号、学习档案、采集题库、保留测验题、模型权重或云端凭据。

## 验证与源码

在仓库根目录执行两项端到端检查。浏览器测试使用本机 Edge 或 Chrome 的独立临时配置。

```powershell
Push-Location app
..\.venv\Scripts\python.exe -B -X utf8 -m unittest -v tests.test_public_retry tests.test_public_demo
Pop-Location
```

| 要检查的行为 | 对应文件 |
| --- | --- |
| 演示账号、班级、题库和任务如何生成 | [本地启动器](app/demo.py) |
| 首答、重试和提示如何影响独立作答判定 | [练习记录](app/learning_evidence.py) · [浏览器回归测试](app/tests/test_public_retry.py) |
| 如何从已批改的错题选出巩固练习 | [错题组卷](app/ict_agent/class_remedial.py) · [师生回归测试](app/tests/test_public_demo.py) |
| 知识点状态如何呈现 | [知识导图组件](app/ict_agent/knowledge_ui/src) |

数学排版使用 [KaTeX](vendor/katex/LICENSE)。知识导图打包使用的 React、Scheduler 和 Remotion 等组件保留了各自的[许可说明](vendor/licenses)。
