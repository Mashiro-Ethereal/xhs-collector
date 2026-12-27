# XHS Collector · 小红书采集与面经知识库

给一个主题和几组搜索词，在自己已登录的 Chrome 里搜索小红书，选出想读的笔记，保存正文、评论、图片和视频。生成的本地网页支持按标题、正文和评论搜索。不同主题命中同一笔记时，沿用原编号和已下载的文件。

可以在终端手动选帖，也可以让 Codex 按自定义目标逐页初筛。手动路径只需要 Python、Node.js 和浏览器。仓库从空库启动，示例使用虚构主题。

**面经模式**支持从原帖提取问题、合并相同考点、核对招聘机会、对比公司和团队，生成带题源的离线知识库。详见[完整面经流程](#面经招聘情报与知识库)。

## 先体验离线示例

[下载源码 ZIP](https://github.com/Mashiro-Ethereal/xhs-collector/archive/refs/heads/main.zip)，解压后在项目根目录执行以下命令。只需 Python 3.11+ 和 macOS 或 Linux，无需安装 npm 依赖、登录平台或调用模型。

```sh
python3 scripts/demo.py
```

打开最后一行显示的 `data/demo-…/求职知识库.html`。示例用虚构帖子和预设判断，走完实际的入库、归题、招聘提取和网页构建。可以从 **统一题库 → CO01 → 原始问法** 查看两种问法如何合并，再从 **知识目录** 练习自测。每次生成独立的示例目录，和正式采集分开。

## 快速开始

推荐 macOS，脚本依赖 POSIX 文件锁 `fcntl`，原生 Windows 暂不支持。准备 Python 3.11+、Node.js 20.18.1+、npm、Git、curl 和 Chrome。Python 只用标准库。

### 1. 安装和离线自检

下载源码 ZIP 并解压，在包含 `package.json` 的目录打开终端。也可以用 Git 克隆仓库。运行

```sh
npm ci --ignore-scripts
npm run setup
npm test
python3 scripts/search.py init
```

安装固定版本的 OpenCLI 后，`setup` 将搜索适配补丁应用到项目自己的 `node_modules`。每次重新执行 `npm ci` 后运行一次 `npm run setup`。测试使用临时数据库和模拟页面。重复执行 `init` 保留已有数据。

### 2. 在自己的 Chrome 里连接 OpenCLI

在准备使用的浏览器配置中安装 [OpenCLI Browser Bridge](https://chromewebstore.google.com/detail/opencli/ildkmabpimmkaediidaifkhjpohdnifk)，也可从 [OpenCLI Releases](https://github.com/jackwener/OpenCLI/releases) 获取扩展。原采集环境用 OpenCLI 2.1.0 和扩展 1.0.28。扩展具备浏览器自动化权限，建议使用单独的 Chrome 个人资料。登录小红书并保持浏览器运行，然后检查连接。

```sh
OPENCLI_CONFIG_DIR="$PWD/data/opencli" ./node_modules/.bin/opencli doctor
```

确认 `extensionConnected` 和 `connectivity.ok` 为真。若未连接，先检查扩展是否在这个 Chrome 配置中启用。程序沿用本机登录状态，无需复制 Cookie。浏览器可能打开后台窗口。

### 3. 第一次只搜 3 条，选 1 篇试读

```sh
python3 scripts/search.py configure 徒步 -q '周末徒步路线' --limit 3
python3 scripts/search.py run 徒步
```

`configure` 只预览，`run` 才访问平台。复制输出中以 `_搜索` 结尾的完整批次名，替换下面引号里的文字。

```sh
batch='替换成刚才的完整批次名'
python3 scripts/screen.py list "$batch"
```

假设列表里的编号 1 是你要保存的笔记，执行以下命令。请以实际编号为准。**select 一次选定本批要保留的全部待筛选编号**，例如 `select "$batch" 1 3`。其余待筛选项会被排除。已有详情自动复用。如果全部是复用帖或搜索为空，改用 `prepare "$batch"` 完成筛选。

```sh
python3 scripts/screen.py select "$batch" 1
python3 scripts/fetch.py run "$batch"
python3 scripts/fetch.py check "$batch"
python3 scripts/reader.py
```

双击 `data/index.html` 阅读。点击标题展开，点击图片查看原图。新增或补采后再次运行 `reader.py` 刷新。阅读页和 `data/notes/` 需放在一起。视频播放取决于本机浏览器支持的编码。

## 自定义采集

### 任意主题

```sh
python3 scripts/search.py configure 徒步 -q '周末徒步路线' -q '近郊徒步 公交' \
  --latest --limit 8 --comments sample --goal '优先保留有交通方式、里程和耗时的路线记录'
python3 scripts/search.py preview 徒步
```

可以重复传入 `-q`，相同搜索词只用一次。省略时直接搜索主题名。每词上限 1 到 20 条，默认 20 条，默认综合排序，`--latest` 按最新排序。重新配置会替换同名主题的设置，已开始的批次继续使用原设置。搜索已完成时再执行 `run` 会新建批次。

| 评论模式 | 首次采集的范围 |
| --- | --- |
| `sample`（通用默认） | 按页面顺序取前 5 条，含楼中楼。前 5 条有作者回复时扩至 20 条。 |
| `full` | 尝试展开全部评论和回复。复用旧抽样帖时补查全量。 |
| `interview` | 招聘、转正、薪资、面试流程等线索触发全量，其余按抽样规则。 |

页面折叠、删除或加载不全时，程序会记录差额。复查按评论 ID 合并，保留旧编号。抽样上限内的完整性与页面总量分别检查。

### 面经示例

```sh
python3 scripts/search.py configure 示例公司 --interview --team 研究组 --plan 校招计划 \
  --goal '保留算法研究岗面经、实习体验和招聘信息'
```

用 [面经词表](examples/interview.json) 展开公司、团队和人才计划。支持多个 `--team` 和 `--plan`，默认采用 `interview` 评论模式。可以用自定义 `-q` 代替模板，单独指定 `--comments interview`。

### 可选的 AI 初筛

用 `prepare` 和 `submit` 代替手动 `select`。在你信任的 Codex 会话中给出批次名和筛选目标，要求它按 [初筛提示词](scripts/screen.md) 逐页提交。只把你愿意提供给模型的资料交给它。脚本本身不会调用模型。

```sh
python3 scripts/screen.py prepare "$batch"
# 下方为格式示例，替换为当前页的真实编号和判断
echo '[{"编号":1,"决策":"优先采集","理由":"标题包含完整路线和公交起点"}]' | python3 scripts/screen.py submit "$batch"
```

每页最多 25 篇。可选决策为「优先采集」「普通采集」「排除」。中断后重新 `prepare`，完成后执行 `fetch.py run`。

## 面经、招聘情报与知识库

### 在 Codex 里完成一轮

第一次执行 `init` 会把[示例求职偏好](examples/preferences.json)复制到 `data/preferences.json`。按自己的目标岗位、城市、实习时长等修改本地文件，再运行 `python3 scripts/search.py init` 载入。已开始初筛的批次会沿用首次准备时的筛选偏好。资料和模型处理结果留在你自己的工作目录。

连接好 Chrome 后，在仓库根目录打开 Codex，替换下面的公司和团队。建议先用一条自定义搜索词试跑。

> 请按 AGENTS.md 完成一轮面经采集和整理。主题是示例公司，搜索词只用“示例公司 搜索组 面经”，每词最多 3 篇，评论用 interview 模式。按 data/preferences.json 初筛，采集入选帖，阅读全文和图片，归题前先 match，提取招聘机会，分别整理公司和团队情报，发布离线知识库。列出缺口和待核项。

如果已经用 `--interview` 配置了公司，可以直接执行以下命令。普通搜索和招聘专搜各生成一个批次，分别处理。招聘专搜按最新排序，尝试读取全部评论。

```sh
python3 scripts/search.py run 示例公司
python3 scripts/search.py preview 示例公司 --jobs
python3 scripts/search.py run 示例公司 --jobs
```

### 在已有批次上整理

先按前文完成初筛和详情采集，再运行以下命令。也可直接用 `fetch.py run "$batch" --finish` 在采集后进入整理。

```sh
python3 scripts/finish.py "$batch"
```

默认输出下一项任务。返回 3 时，按屏幕指引执行 `prepare`，读完资料，**将一个 JSON 对象通过标准输入交给屏幕打印的 `finish.py … --submit`**。可以交给当前 Codex 会话完成，也可手动提交。中断后重跑同一条 `finish.py` 命令。只采集了部分编号时，在批次名后加上相同编号。

| 阶段 | 处理方式 |
| --- | --- |
| [全文研判](prompts/AI全文研判提示词.md) | 逐篇核对正文、媒体和评论，按经历分开提取原题和求职信息，每条记录都有来源。 |
| [面经归题](prompts/AI题库归题提示词.md) | 先用 `dedup.py match 条目编号 关键词` 找候选，按实际作答要求归入同题或新建标准题。整篇归完才切换题源。 |
| [招聘机会](prompts/AI招聘机会提示词.md) | 合并同一岗位的不同来源，核对时长、渠道和时效。发布方明确招募满 7 天后标记待复核。 |
| [公司和团队情报](prompts/AI情报汇总提示词.md) | 按主题汇总，分别记录资料结论、说法分歧、匹配分析和待核实项。 |

**可选的自动整理**。安装并登录支持相应参数的 Codex CLI 后，运行 `python3 scripts/finish.py "$batch" --auto`。这会调用本机 `codex exec`，把相关笔记、评论、求职偏好及媒体等交给模型，使用你的账号和额度。请仅处理可以提供给模型的材料。采集、手动提交和构建网页均可独立运行。媒体读取或模型调用失败时，已提交的进度保留。

整理返回 0 表示已发布，1 表示中止，2 可能是已发布但有评论缺口或命令参数错误，3 表示需要继续提交，4 表示有待核题且只发布了有效结果。这里的发布是写入本地文件。

### 阅读、复习和追溯

打开 `data/求职知识库.html`。从首页可以进入全部笔记、统一题库、公司情报、招聘机会、题库总结和知识目录。题号能回到原始问法与笔记，情报附来源。收藏和批注存在当前浏览器，可在“全部笔记”页导出。岗位清单另存为 `data/招聘机会库.md`。

```sh
python3 scripts/build.py                         # 只重建网页
python3 scripts/dedup.py status                  # 查看归题进度
python3 scripts/dedup.py show CO01               # 查看题源
python3 scripts/intel_summary.py show 示例公司 --sources
python3 scripts/jobs.py due                      # 待复核岗位
python3 scripts/jobs.py show 1                   # 机会编号
python3 scripts/jobs.py refresh 3                # 在线复核，参数为笔记编号
```

归题保留原始问法，分级、参考答案和专题讲解由使用者补充。可参考离线示例输出目录中的 `study/`。在自己的 `data/study/` 下创建以下文件后执行 `python3 scripts/build.py`。

- `分级/第一批.tsv` 每行用制表符分隔题号、P0 至 P3 级别和理由，无表头。例如 `CO01	P0	两篇面经都问到了边界条件`。
- `答案/CO01.md` 为已分级的题目填写 Markdown 答案，支持代码块、表格和以“出处：”开头的来源行。
- `知识/binary-search.md` 用一级标题写篇名，每节按 `## bounds | 边界条件 | CO01 CO02` 写章节标识、标题和已有题号，再写讲解正文。文件名和章节标识使用小写英文、数字和连字符。

## 进度、续采和异常

| 操作 | 命令 |
| --- | --- |
| 查找批次名和剩余任务 | `python3 scripts/search.py status` |
| 续搜未完成的批次 | `python3 scripts/search.py resume "$batch"` |
| 离线重建搜索统计 | `python3 scripts/search.py merge "$batch"` |
| 续采全部入选笔记 | `python3 scripts/fetch.py run "$batch"` |
| 仅采集指定编号 | `python3 scripts/fetch.py run "$batch" 1 3` |
| 复核仍有缺口的评论 | `python3 scripts/fetch.py comments "$batch"` |
| 离线核对快照、评论及媒体 | `python3 scripts/fetch.py check "$batch"` |

搜索操作至少间隔 10 秒。详情、评论复查、零评论核对和媒体补取共用 60 秒的启动间隔，每 20 次休息 5 分钟。遇到限流时暂停至少 10 分钟，到期再决定是否继续。登录失效或需要验证时立即停止，由本人在网页处理，确认恢复后执行 `python3 scripts/search.py confirm`，再续跑。确认命令无法缩短限流等待。请遵守平台规则，只处理自己有权访问和保存的内容。

详情命令退出码 0 表示通过，1 表示出现异常，2 可能是评论待核对或参数错误，请查看终端提示。缺图时重跑 `run` 可复用快照和有效文件。网页结构变化时先用一篇排查，再继续整批。

## 文件和隐私

| 本地路径 | 内容 |
| --- | --- |
| `data/采集索引.sqlite` | 主题、搜索命中、全局编号、筛选决策和调度记录 |
| `data/采集批次/<批次名>/搜索统计.md` | 每词命中、去重和新增数量 |
| `data/notes/<笔记ID>/` | 页面快照、正文、评论 JSON、图片、视频和评论附图 |
| `data/求职知识库.html` | 面经、情报和岗位总览，需保留同目录下的阅读数据和 notes/ |
| `data/preferences.json` | 本地求职偏好，修改后重新执行 init |
| `data/index.html` | 全库离线阅读页 |
| `data/opencli/` | 项目本地的 OpenCLI 配置 |

`data/` 已被 Git 忽略，里面可能含作者信息、评论和带临时访问参数的链接。分享程序请使用 GitHub 的源码 ZIP 或 `git archive`，避免把工作目录整体打包。备份资料时请单独妥善保管整个 `data/`。

## 实现与依赖

搜索和去重见 [search.py](scripts/search.py) 与 [search_db.py](scripts/search_db.py)，详情归档见 [fetch.py](scripts/fetch.py)，页面读取见 [read.js](scripts/read.js)，媒体校验见 [detail_media.py](scripts/detail_media.py)，请求间隔和暂停规则见 [pacing.py](scripts/pacing.py)。

本项目依赖 [OpenCLI](https://github.com/jackwener/OpenCLI)。[适配补丁](patches/xiaohongshu-search-2.1.0.patch) 修改其 2.1.0 版小红书搜索页面路径匹配和筛选面板交互。补丁涉及的上游代码遵循 [Apache License 2.0](patches/OpenCLI-LICENSE)。
