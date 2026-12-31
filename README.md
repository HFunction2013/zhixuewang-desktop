# 智学网成绩助手（Zhixue Scores）

Windows 桌面小工具：登录你自己的智学网账号，查看、趋势分析和导出**每一次考试与作业的成绩**。

> 数据只保存在你自己的电脑上：登录 Cookie 存在 `%APPDATA%\ZhixueScores\session.json`，不会上传到任何第三方服务器。

## 功能

- **登录**：支持两种方式
  - 账号密码登录：软件会打开系统 Edge / Chrome，自动填好账号密码，你只需完成人机验证（滑块 / 图形），登录成功后窗口自动关闭。
  - Cookie 登录：在浏览器登录智学网网页版后，把 Cookie 粘贴进软件即可（最稳定）。
- **总览**：考了几次、最近一次考试 / 作业得分、平均得分率、总分走势、最近一次考试各科得分率。
- **考试**：按时间倒序列出全部考试，点开可看总分、各科得分 / 满分 / 得分率 / 排名。
- **作业**：列出全部作业及得分（含题目数、答对题数、班级平均分 / 最高分），点开可看科目明细。
  - 学生账号：优先走 `zxbReport` 作业接口；
  - 家长账号（`zxbReport` 返回 40210）：改走**手机端（App）作业接口**——用网页登录态换取 `middleweb/newToken`，再请求 `mhw.zhixue.com` 的 `stuapp/getStudentHomeWorkList`（作业列表）与 `hwreport/student/studentReport`（作业学情报告总览）；
  - 若手机端接口不可用，再回退到 H5 报告页的 `reportList/baseInfo` + `getUserExamList?reportType=homework`。
- **学情报告**（对齐智学网手机 App 的「学情报告」）：选择一次考试或作业即可查看
  - 主报告：总分 / 满分 / 得分率、各科得分与等第标签（如「很赞」「偏科」）；
  - 学科诊断：发挥水平条形图、诊断点评（如「尽管生物学不错，但英语附加有些偏科哦」）；
  - 成绩等第趋势：班级 / 年级两档等第（A/B/C/D/E）变化；
  - 单科「学科报告」：知识点权重与掌握程度、本科等第趋势、逐题得分与我的答案 / 正确答案 / 解析、答题卡原图；
  - **作业学情报告**（手机端 `hwreport/student/studentReport` + `hwreport/question/getStuReportDetail`）：我的得分 / 得分率、班级平均分 / 最高分、提交时间、用时与班级平均用时、批改人，按题型分组的逐题对错色块（正确 / 半对 / 错误 / 未批，含「优」「评」角标），点「查看逐题详情」可看每题我的答案（含作答图片）、批改结果、得分与老师评语。
- **答题详情**：每科可进一步查看逐题得分、错题解析（题目 / 我的答案 / 正确答案 / 解析）、已批改答题卡图片。
- **成绩趋势**：选择总分或任意科目，查看得分率 / 原始分数随考试的变化，以及最高、最低、平均分。
- **导出**：一键导出 Excel（`.xlsx`）或 CSV，文件保存在 `%APPDATA%\ZhixueScores\exports\`，可直接打开所在文件夹。

## 界面预览

| 总览 | 考试详情 |
| --- | --- |
| ![总览](docs/screenshots/overview.png) | ![考试详情](docs/screenshots/exam-detail.png) |

| 答题详情 | 成绩趋势 | 登录 |
| --- | --- | --- |
| ![答题详情](docs/screenshots/paper-detail.png) | ![成绩趋势](docs/screenshots/trends.png) | ![登录](docs/screenshots/login.png) |

| 学情报告 | 学科报告（知识点 / 逐题答案 / 答题卡） |
| --- | --- |
| ![学情报告](docs/screenshots/study-report.png) | ![学科报告](docs/screenshots/study-paper.png) |

（前五张截图使用演示数据；学情报告两张为真实账号数据，已做匿名处理）

## 下载使用

到 [Releases](../../releases) 下载最新的 `ZhixueScores.exe`，双击运行即可（Windows 10 / 11 64 位）。

- 首次启动会显示登录页。
- 软件界面使用系统自带的 WebView2 渲染；如果系统缺少 WebView2 运行时，会自动改用默认浏览器打开界面（功能相同）。
- 若 SmartScreen 提示“未知发布者”，点击“更多信息 → 仍要运行”（未购买代码签名证书的个人项目常见提示）。

## 从源码运行

```bash
python 3.12
pip install -r requirements.txt
pip install -e .
python -m zhixue_scores
```

可选参数：

```
python -m zhixue_scores --port 0            # 本地服务端口（默认随机空闲端口）
python -m zhixue_scores --browser           # 用系统浏览器打开界面而不是桌面窗口
python -m zhixue_scores --serve             # 仅启动本地服务
python -m zhixue_scores --data-dir D:\data  # 自定义数据目录
```

## 打包 Windows 单文件 exe

推送到 `main` 后 GitHub Actions 会在 `windows-latest` 上自动打包并上传 Artifact；推送 `v*` 标签时会自动创建 Release 并附上 `ZhixueScores.exe`：

```bash
git tag v1.0.0
git push origin v1.0.0
```

本地打包：

```bash
pip install -r requirements.txt pyinstaller
pyinstaller --noconfirm --clean packaging/zhixue-scores.spec
```

## 项目结构

```
src/zhixue_scores/
  api_client.py      # 智学网 HTTP 客户端（Cookie + XToken 签名、zxbReport / zhixuebao 接口、手机端 mhw 作业接口）
  login_browser.py   # Playwright 驱动系统 Edge / Chrome 完成账号密码登录
  service.py         # 登录态管理、考试/作业/答题详情聚合、学情报告（诊断/知识点/等第趋势/逐题答案）、本地缓存
  exporter.py        # Excel / CSV 导出
  server.py          # 127.0.0.1 本地 JSON API 与静态页面
  web/               # 前端页面（原生 JS + ECharts，全部本地资源，无外网依赖）
  __main__.py        # 入口：本地服务 + pywebview 桌面窗口（失败时回退系统浏览器）
tools/probe.py       # 开发工具：用真实 Cookie 抓取原始接口响应，方便适配接口变化
tests/               # 单元测试（解析、聚合、导出、本地服务）
packaging/           # PyInstaller spec / 启动脚本 / 图标
```

## 开发与测试

```bash
pip install -r requirements.txt pytest
python -m pytest -q
```

接口适配：智学网接口可能变动，可用 `tools/probe.py` 把真实响应导出到 `probe_out/` 逐项核对（Cookie 本身不会被写出）：

```bash
python tools/probe.py --cookie-file cookie.txt --with-legacy --with-mobile --out probe_out
```

`--with-mobile` 会额外探测手机端作业接口（token、作业列表、作业学情报告总览 / 逐题详情），便于核对返回字段。

## 免责声明

本项目仅供个人学习与技术交流，仅用于查询**你自己合法账号**的成绩，不提供任何账号信息，不做批量抓取或作弊用途。接口来自智学网公开网页端/App 端，若官方调整接口导致部分功能不可用，欢迎反馈。

接口调研参考了开源项目 [anwenhu/zhixuewang-python](https://github.com/anwenhu/zhixuewang-python) 与 [JerryPig678/zhixuewang_http](https://github.com/JerryPig678/zhixuewang_http)（zxbReport 作业/考试接口），以及 [LSCube7/Zhixue_Helper](https://github.com/LSCube7/Zhixue_Helper)（手机端 `mhw.zhixue.com` 作业接口与 `middleweb/newToken` 换取方式）。

## License

[MIT](LICENSE)