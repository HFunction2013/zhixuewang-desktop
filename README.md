# 智学网成绩助手（Zhixue Scores）

Windows 桌面小工具：登录你自己的智学网账号，查看、趋势分析和导出**每一次考试与作业的成绩**。

> 数据只保存在你自己的电脑上：登录令牌存在 `%APPDATA%\ZhixueScores\session.json`，不会上传到任何第三方服务器。

## 功能

- **登录**：账号密码 + 图形验证码登录，**与手机 App 内的讯飞通行证 SDK 使用同一套登录协议**——不打开浏览器、不需要扫码、不需要粘贴 Cookie。
  - 先点登录卡片里的「获取验证码」（或直接点「登录」），从讯飞通行证 `POST https://open.changyan.com/sso/v1/api`（`method=sso.account.login.captcha`）取一张 4 位图形验证码（`captchaType=pic`，点击图片可换一张）；
  - 再点「登录」提交：密码在本机按 App 内 OAuth SDK 的做法做 RSA/ECB/PKCS1Padding 加密（明文反转后加密，公钥模数与指数取自反编译的 App，`com.iflytek.oauth.commonlogin.c.a`）后调用 `method=sso.login.account.v2`（带 `captchaType=pic`、`captchaId`、`captchaCode`），拿到通行证凭据 `tgt`；
  - 随后 `method=sso.extend.tgt` 换一张发给智学网容器的票据 `at`（`deviceId` 与登录时保持一致），再 POST `https://www.zhixue.com/container/app/login/casLogin`（`at` + `userId`）换取智学网的 `token`；
  - 登录成功后用 `token` 鉴权（请求头 `sucUserToken` + `userId` 加密头 + `token` 参数，以及 App 的 `authbizcode / authguid / authtimestamp / authtoken` 签名头与设备头）；
  - 失败情况按通行证返回的 `code` 给出中文提示：`mismatched.argument.captcha` →「图形验证码错误或已过期」（验证码一次性，失败后界面会自动换一张新图）、`error.credentials.bad / user.not.exist` →「账号或密码错误」、`error.credentials.user.forbidden` →「账号已被限制登录」、`error.credentials.bad.multi` →「密码错误次数过多」、`password.is.weak` →「密码强度不足」；
  - 说明：App 旧的 `/container/app/login?` 密码直连接口现已失效（对真实账号恒返回 `1002`），所以改用上面这条 App 真正在用的通行证登录链路；全流程只发手机端接口请求，不使用任何网页端 Cookie / XToken。
- **总览**：考了几次、最近一次考试 / 作业得分、平均得分率、总分走势、最近一次考试各科得分率。
- **家长账号切换孩子**：页头的孩子下拉框可切换当前孩子；切换时按手机 App 的做法调用 `GET /container/app/center/binds/setChangeChildren?userId=<孩子 id>` 让服务端切换当前孩子（学情报告接口会忽略 `childrenId` 参数，只返回服务端当前孩子的数据），切换后自动清空缓存并重新加载该孩子的考试 / 作业。
- **考试 / 作业列表**：与手机端「学情报告」（H5 `www.zhixue.com/zxbReport/*`）一致：先取 `POST /zxbReport/base/common/academicYear` 的学年列表，再按学年分页调用 `POST /zxbReport/report/getPageAllExamList`（`reportType=exam|homework`，`startSchoolYear/endSchoolYear` 为学年起止毫秒时间戳）；无数据的学年返回 `40210` 按空处理。该接口不可用时自动回退旧的 `POST /zhixuebao/report/getPageAllExamList`。
- **考试**：按时间倒序列出全部考试，点开可看总分、各科得分 / 满分 / 得分率 / 排名。
- **作业**：列出全部作业及得分、满分、得分率、科目、类型；
  - **作业报告（家长端学情报告 → 作业报告）**：优先调用家长端 H5 `parentapp/htmHwReport` 的接口——`getUserInfo` 取当前孩子与学校，`getHomeworkList`（`ali-bg.zhixue.com/api-parentReport/migrate/homework`）按学年分页拉取日常作业列表（如八年级物理晚练、命题作文专题等），`getSupportSubject` 补全科目名；与手机端「学情报告 → 作业报告」页一致。列表行本身不带分数，加载列表时按 `homeworkId` 并发调用 `getHomeworkReportDetail` 回填每条作业的**得分**（`score`）、**满分**（逐题 `standardScore` 汇总；缺失或小于得分时按 `score / scoreRate` 反推）与**得分率**（`scoreRate`，缺失时按得分 / 满分计算），首次全量加载约 10–15 秒，结果随列表写入本地缓存，后续启动直接读取缓存。该列表为空或不可用时自动回退下面的旧接口；
  - 同时会尝试旧版 App 的作业 H5 接口（`mhw.zhixue.com` 的 `stuapp/getStudentHomeWorkList` 与 `hwreport/student/studentReport`），把 `hwId / classId / stuHwId` 等参数合并进作业条目，用于旧版「作业学情报告」和逐题详情；该接口不可用时自动只用手机端主接口，不影响列表与得分；
  - 家长账号下的作业列表接口常返回 `40210`（未获取到考试数据），此时若作业 H5 列表正常应答但为 0 条，按「暂无作业」展示空列表，而不是报错。
- **学情报告**（对齐智学网手机 App 的「学情报告」，数据全部来自手机端接口）：
  - 主报告：优先 `GET /zxbReport/report/exam/getReportMain?examId=<id>`（手机端学情报告 H5 的接口，返回 `paperList` 各科 `userScore/standardScore` 与 `totalScore` 总分；未发布 / 无权限时返回 200 空响应或 `40201`，按无数据处理并回退旧的 `POST /zhixuebao/report/getRecentAllExamInfo`）；`POST app.zhixue.com/study/newreport/paper/getScoreGap` 取各科班级平均分、最高分与分差；
  - 各科满分与得分率：`GET /zhixuebao/report/getPaperAnalysis` 逐题得分汇总得到（手机端列表接口不直接给单科满分），同时统计题目数与失分题数；
  - 单科「学科报告」：知识点掌握表（由逐题解析中的知识点汇总：题目占比 / 我的得分率）、逐题得分与我的答案 / 正确答案 / 解析、本科历次考试得分率走势；
  - **作业报告**（`gece.zhixue.com/api-platform-report/api/platform/wow/getHomeworkReportInfo` + `getHomeworkReportDetail`）：先通过 `getStuTokenById` 用家长 token 换取当前孩子的报告 token，再展示掌握度 / 得分 / 得分率、提交时间、班级平均与最高掌握度、作业说明、知识点掌握度列表，按题型分组的逐题对错色块（正确 / 半对 / 错误 / 未批）；点「查看逐题详情」可看每题我的答案（含作答图片）、批改结果、得分、题目解析（含知识点、标准答案、解析）；
  - **AI 作文报告**（家长端 H5 评批一体：`getAiCompositionTopic` + `findStuReport`）：作文类作业（`hwQueryType=ai_hw_composition`）在学情报告中显示「作文 · 报告详情」——学生 / 班级、得分 / 满分（如 42/50 分）与等级（如「二类」）、得分率；**总评**（总评文字、中心 / 内容 / 结构 / 表达 / 规范分项评分、寄语）；**全文建议与润色**（「建议」按中心 / 开头 / 中间 / 结尾给出点评、建议与示例；「润色」逐段原文 / 润色后对照及字词修改）；**原文点评**（开头 / 结尾 / 佳句 / 病句等标注点评与建议、错别字修改列表）；**查看原卷**（弹出作文扫描原图，可点击放大）；
  - **旧版作业学情报告**（手机端 `hwreport/student/studentReport` + `hwreport/question/getStuReportDetail`）：我的得分 / 得分率、班级平均分 / 最高分、提交时间、用时与班级平均用时、批改人，按题型分组的逐题对错色块（正确 / 半对 / 错误 / 未批，含「优」「评」角标），点「查看逐题详情」可看每题我的答案（含作答图片）、批改结果、得分与老师评语；作业不带 H5 参数时自动回退为考试式报告（各科成绩 + 逐题解析）。
- **手机版全部功能（家长端 H5 / 移动端接口对齐）**：
  - **AI 诊断**：按科目查看近期作业/考试次数、本学期错题总数与等级、优势考点、月度错题趋势（柱状对比平均错题数）与薄弱知识点；支持科目切换与刷新；
  - **AI 规划**：按周次与学科查看 AI 学习规划、学习状态与章节考点；该周未生成规划时显示明确提示；
  - **互动社区**：展示智学网社区首页推荐内容（标题、作者、摘要、图片、点赞/评论/浏览数），支持展开全文与图片放大；
  - **消息中心**：汇总系统通知、活动消息、互动消息及未读状态；
  - **我的**：展示账号信息、已绑定孩子（可切换当前孩子）与优学计划状态；
  - **阶段报告**：按科目查看阶段内作业/考试/个性化练习次数、薄弱/已掌握知识点与建议练习次数；
  - **拍批记录**：支持「任意作业 / AI 错题本」来源、科目与学年筛选，列出批改记录；
  - **历史报告**：展示拍照批改历史记录的正确/错误题数与正确率；
  - **词汇巩固**：展示英语词汇精准练报告与未提交作业数；
  - 考试 / 作业列表新增搜索框与作业科目筛选；
  - 说明：相机拍批、优学计划购买/退款、社区发帖评论等依赖手机原生能力或支付的流程仍需在手机端完成，电脑端展示可查询的状态与记录。
- **答题详情**：每科可进一步查看逐题得分（题号 / 得分 / 满分 / 得分率），由 `GET /zhixuebao/report/getPaperAnalysis` 逐题解析生成。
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

（截图为早期版本界面示意：登录页、学情报告与学科报告的板块已随手机端接口调整，实际以最新版为准）

## 下载使用

到 [Releases](../../releases) 下载最新的 `ZhixueScores.exe`，双击运行即可（Windows 10 / 11 64 位）。

- 首次启动会显示登录页：填账号密码 → 点「登录」（或「获取验证码」）拉取图形验证码 → 输入图片里的 4 位字符后再点「登录」。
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
  api_client.py      # 智学网手机端协议客户端（讯飞通行证 SSO + 图形验证码登录、token/签名/设备请求头、报告/解析/学情与作业 H5 接口）
  service.py         # 登录态管理、考试/作业/答题详情聚合、学情报告（各科对比/知识点/逐题答案/走势）、本地缓存
  exporter.py        # Excel / CSV 导出
  server.py          # 127.0.0.1 本地 JSON API 与静态页面
  web/               # 前端页面（原生 JS + ECharts，全部本地资源，无外网依赖）
  __main__.py        # 入口：本地服务 + pywebview 桌面窗口（失败时回退系统浏览器）
tools/probe.py       # 开发工具：用真实账号登录后抓取手机端原始接口响应，方便适配接口变化
tests/               # 单元测试（解析、聚合、导出、本地服务）
packaging/           # PyInstaller spec / 启动脚本 / 图标
```

## 开发与测试

```bash
pip install -r requirements.txt pytest
python -m pytest -q
```

接口适配：智学网接口可能变动，可用 `tools/probe.py` 用你自己的账号登录后把手机端原始响应导出到 `probe_out/` 逐项核对（密码不会被写出）：

```bash
python tools/probe.py --username 13xxxxxxxxx --out probe_out    # 密码可写在 ZHIXUE_PASSWORD 环境变量里
```

`probe.py` 会先把图形验证码存成 `probe_out/captcha.jpg` 并在终端提示输入图片里的字符（也可以用 `--captcha-id` / `--captcha-code` 直接传入）。

会依次抓取：登录结果（token 打码）、`getUserInfo`、最近考试、考试/作业列表、考试报告、单科逐题解析、班级对比（`getScoreGap` / `getReportCard`）、失分题 / 分数分布、试卷 H5 入口，以及作业 H5 列表与作业学情报告。

## 免责声明

本项目仅供个人学习与技术交流，仅用于查询**你自己合法账号**的成绩，不提供任何账号信息，不做批量抓取或作弊用途。接口来自智学网公开网页端/App 端，若官方调整接口导致部分功能不可用，欢迎反馈。

接口调研参考了 [anwenhu/zhixuewang-python](https://github.com/anwenhu/zhixuewang-python)、手机端接口仓库 [HFunction2013/ZhixueWangApi](https://github.com/HFunction2013/ZhixueWangApi)（登录与全部接口清单）、反编译的手机 App 源码（`com.iflytek.elpmobile.smartlearning` 1.8.2624，核对请求头、参数与响应模型），以及 [LSCube7/Zhixue_Helper](https://github.com/LSCube7/Zhixue_Helper)（手机端 `mhw.zhixue.com` 作业接口）。

## License

[MIT](LICENSE)