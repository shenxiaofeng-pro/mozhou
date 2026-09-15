# 当前任务

## 作品回收站（2026-09-16）

- [x] T1 数据与事务安全：迁移、回收/恢复/彻底删除、旧入口和写入竞态保护；通过迁移、生命周期、共享资产及跨项目安全测试。
- [x] T2 书架与回收站交互：入口、恢复、确认、失败及键盘体验；通过组件测试与空书架验收。
- [x] T3 全链路验证与交付：完整 `pnpm run verify`、隔离浏览器验收、只读核对真实作品、更新文档与进度。

## AI 主写、作者主导闭环（M28–M36）

- [x] M28 稿件安全与参考模式恢复能力
  - Acceptance：旧候选绝不覆盖新稿；失败参考应用可停用，AI 可恢复。
  - Verify：专项 API/Web/迁移/归档测试与完整 `pnpm run verify`。
- [x] M29 AI-first 人工选题台
  - Acceptance：选题可持久化、比较、锁定和确认；新项目默认进入选题任务。
  - Verify：TopicDecision API/Prompt/Web/浏览器测试。
- [x] M30 长篇拆解与写作模式 v2
  - Acceptance：单书与 300 万字阶段卡可用；技法带章节/字符证据与费用预览。
  - Verify：长篇恢复、证据安全、缓存、导入和 UI 测试。
- [ ] M31 多书模式配方与 AI 原创迁移
  - Acceptance：跨项目配方、三套原创迁移和最终蓝图版本门禁完成。
  - Verify：配方编译、原创性、Provider、Web 黄金旅程。
- [ ] M32 统一 CreativeContext 与计划重基
  - Acceptance：所有写作阶段使用相同模式指纹；依赖变化显式失效和重基。
  - Verify：多预算 ContextPacket、计划依赖和隔离测试。
- [ ] M33 ChapterProduction 与候选调整工作台
  - Acceptance：单一 AI 主写入口；候选审校、对照、局部采用、重生成和撤销安全。
  - Verify：生产状态机、版本冲突、Web/浏览器长正文测试。
- [ ] M34 定稿 Canon 与作者偏好反馈闭环
  - Acceptance：最终正文事实和作者确认偏好进入下一章；未确认项保持隔离。
  - Verify：四题材事实、偏好、原子回滚和上下文测试。
- [ ] M35 连续作者工作台与下一章动作
  - Acceptance：四阶段、单一下一步、URL 恢复、定稿直达下一章和键盘可达。
  - Verify：next_action、Web 黄金旅程、1280/1040/760 浏览器。
- [ ] M36 四题材质量、完整 E2E 与封闭测试门
  - Acceptance：工程闭环全绿；真实作者验证与工程完成状态分开记录。
  - Verify：`pnpm run verify`、release preflight、桌面/浏览器、安全与封闭测试协议。

## 东方玄幻与西方奇幻（M24–M27）

- [x] M24 四题材契约与无损兼容
  - Acceptance：创建/导入/查询/归档接受四题材，未知 genre 拒绝，旧库与 v10 归档不迁移。
  - Verify：API、契约和归档专项测试。
  - Files：models、contracts、archive tests。
- [x] M25 题材感知 AI、上下文与审校
  - Acceptance：新题材不强加重生逻辑，东方玄幻检查修炼规则，西方奇幻检查魔法/阵营规则。
  - Verify：Prompt、假模型、导演、上下文和审校测试。
  - Files：ai、fake_model、context、continuity、review。
- [x] M26 四题材 UI 与起航模板
  - Acceptance：所有创建/导入/显示入口支持四题材，非重生题材显示故事纪年/起始地域，两类新模板可用。
  - Verify：beta、CreateProjectForm 和共享题材 helper 测试；真实浏览器多视口。
  - Files：beta、genre.ts、相关 React 组件和测试。
- [x] M27 最终验收
  - Acceptance：完整 verify、浏览器和文档通过，工作树干净。
  - Verify：`pnpm run verify`、安全扫描、1280/1040/760 浏览器。

## 已完成：AI 漫剧改编工作台（M18–M23）

- [x] M18 漫剧领域、schema v22 与归档 v10
  - Acceptance：连续小说来源可冻结，季/集/场/版本独立保存，旧库和旧归档无损升级。
  - Verify：数据库、领域和归档专项测试。
  - Files：migration、database、archive、comic_drama、contracts、API。
- [x] M19 AI 季纲与分集候选
  - Acceptance：外发/费用确认、幂等 Job/Artifact、严格来源校验和候选采用完成。
  - Verify：季纲任务专项测试。
  - Files：AI gateway、provider task、job runtime、comic service/API。
- [x] M20 逐集剧本与双批准门
  - Acceptance：大纲未批准不能生成剧本，剧本未批准不物化场次，旧 revision 被阻断。
  - Verify：状态机、任务恢复和小说域零写入专项测试。
  - Files：comic service、AI、API/contracts。
- [x] M21 审校、资产与制作包
  - Acceptance：审校可解释，资产可追踪，MD/JSON/DOCX 只含批准剧集。
  - Verify：规则和导出回环专项测试。
  - Files：comic audit/export、API。
- [x] M22 漫剧工作台 UI
  - Acceptance：作者能从选源完成至少一集批准并导出，760px 核心路径可达。
  - Verify：组件测试与真实浏览器。
  - Files：ComicDramaWorkbenchPage、App、WorkspaceShell、api、styles。
- [x] M23 最终验收
  - Acceptance：完整 Definition of Done 通过，文档和测试基线更新，工作树干净。
  - Verify：`pnpm run verify`、安全检查与浏览器控制台。

## 码字日历体验优化

- [x] 连续创作口径
  - Acceptance：今天未写保留截至昨天的连续天数，负向字数变化计入创作日，候选稿仍排除。
  - Verify：`uv run --project services/api --no-sync pytest services/api/tests/test_author_productivity.py`。
  - Files：`author_productivity.py`、`test_author_productivity.py`。
- [x] 本周优先日历
  - Acceptance：近 7 天及今天首屏可见，过去 35 天紧凑显示，术语改为“字数变化/以修改为主”，辅助文字至少 12px。
  - Verify：AuthorToolsDialog 组件测试、1280/1040/760 浏览器截图与尺寸检查。
  - Files：`AuthorToolsDialog.tsx`、`AuthorToolsDialog.test.tsx`、`styles.css`。
- [x] 作者行动与弹窗键盘体验
  - Acceptance：可回到正文、打开既有日目标设置；支持焦点进入/恢复、Escape、焦点循环、tab 语义和加载状态。
  - Verify：组件测试与真实键盘冒烟。
  - Files：`AuthorToolsDialog.tsx`、`WorkspaceShell.tsx`、对应测试和样式。
- [x] 最终验收
  - Acceptance：完整 Definition of Done 通过，PROGRESS 与测试基线更新，浏览器控制台无 warning/error。
  - Verify：`pnpm run verify` 与真实浏览器。

## 历史任务：PLAN M13–M17 作者智能扩展

### M13 场景语义与情节图原创性检查

- [x] v18 场景图检查、发现与版本化阈值数据模型。
- [x] 多书节点/边/顺序/角色职能确定性比较与黄金集。
- [x] high/medium 门禁、局部重检、归档和报告隐私。
- [x] 拆书实验室报告 UI、真实浏览器与完整 verify。

### M14 AI 增强剧情沙盘

- [x] AI 沙盘结构化契约、Prompt 与 provider adapter 能力。
- [x] 外发/费用预览、可恢复单轮 Job、取消和 Artifact 重放。
- [x] 服务端动作裁决、确定性回退和候选隔离回归。
- [x] AI/规则模式 UI、本地兼容协议浏览器验收与完整 verify。

### M15 资料研究员 Agent

- [x] v20 研究会话、来源快照、发现、冲突和候选模型。
- [x] 本地提取、模型归纳、引用范围复核、缓存与恢复。
- [x] 候选资料卡逐条批准和 ContextPacket 隔离。
- [x] 研究台 UI、注入/伪造引用安全测试、浏览器与完整 verify。

### M16 DOCX/EPUB 导入导出

- [x] ZIP/XML/XHTML 安全解析器与攻击夹具。
- [x] DOCX/EPUB 稿件预览、人工校正和事务导入。
- [x] DOCX/EPUB 生成器、往返一致性和二进制下载。
- [x] macOS/Windows CI、真实浏览器与完整 verify。

### M17 作者效率与关系图谱

- [x] v21 批注、灵感、显式人物关系模型和 42 天日历。
- [x] 批注锚点/过期、灵感候选门、人物/伏笔图谱服务。
- [x] 连载台、批注、灵感箱、图谱 UI 与快捷键。
- [x] 性能/可访问性/窄屏浏览器与最终完整 verify。

### 最终收尾

- [x] 更新 PROGRESS、能力矩阵、README、ADR 与遗留风险。
- [x] 安全审查、依赖/密钥扫描、全量构建测试；远端三项 CI 继续由既有分支保护在推送/PR 时执行。

## PLAN M2：可恢复 AI 任务运行时

- [x] 冻结任务状态机、幂等键、租约与重启恢复 ADR。
- [x] 建立 v4 Job、Attempt、Chunk、Artifact、Event 表与单机 worker 基础设施。
- [x] 提供任务列表、详情、产物查看、取消与重试 API，并把任务历史纳入项目归档。
- [x] 将拆书 Map、单书 Reduce、跨书 Fusion 迁移为可恢复分块任务。
- [x] 将真实章纲与写章迁移为幂等后台任务。
- [x] 实现前端任务中心、进度、取消、失败块重试和结果继续采用。
- [x] 完成第 1/20/39 块、Reduce、断网、限流、格式错误、取消和桌面重启故障验收。

## PLAN M1：创作可信度与核心可达性热修

- [x] 用 60 条正式事实复现并修复 AI 上下文只取最早 50 条的问题。
- [x] 在 1040、900、760 像素宽度提供可访问的 AI 导演入口。
- [x] 增加项目概要与章节正文按需读取接口，旧 Workspace 契约并存一版。
- [x] 建立 v1→v2→v3 显式顺序迁移与失败恢复验证。
- [x] 为桌面 sidecar 和 Web API 请求增加启动期随机会话令牌。
- [x] 执行 M1 完整自动化、真实浏览器和桌面验收。

## PLAN M0：工程治理与计划对齐（已完成）

- [x] 保存用户数据库一致性备份并建立 Git 基线。
- [x] 建立跨平台开发进程编排、仓库守卫和依赖扫描。
- [x] 建立 macOS/Windows verify 与 security CI。
- [x] 记录架构决策并建立真实能力状态矩阵。
- [x] macOS、Windows 和 security 首轮远端 CI 全绿。
- [x] 在全新目录验证锁文件安装和完整 verify。
- [x] 验证基线标签恢复，并冻结 0.1.0 基线。
- [x] 按产品负责人确认的免费私有仓库方案安装本地 pre-push 门，阻止直接更新或删除 main，并保留 PR 三项 CI 纪律。

以下内容是 R2 历史交付记录，不再作为当前未完成清单。

## R2 历史交付

- [x] 稳定数据目录
  - Acceptance：默认数据库位于 OS 用户应用数据目录，且不依赖启动目录；显式环境变量仍可覆盖。
  - Verify：配置单元测试。
  - Files：`config.py`、`test_config.py`。

- [x] 旧库无损迁移
  - Acceptance：目标不存在时通过 SQLite 一致性备份复制旧库，旧文件保留，目标已存在不覆盖。
  - Verify：迁移单元测试和现有开发库核验。
  - Files：`config.py`、`test_config.py`。

- [x] 数据库升级保护
  - Acceptance：schema version 可追踪；升级前创建备份；重复启动不重复备份；损坏或未来版本数据库拒绝写入。
  - Verify：数据库单元测试。
  - Files：`database.py`、`test_database.py`。

- [x] R2.1 发布门验证
  - Acceptance：lint、类型、全量测试、Web build、Rust check 全通过，现有作品迁移后数量一致。
  - Verify：`pnpm run verify` 和只读数据核验。

- [x] 桌面 API sidecar
  - Acceptance：桌面进程自行启动 FastAPI，动态选择仅监听 127.0.0.1 的端口，健康检查成功后再开放工作台，退出时回收子进程。
  - Verify：Rust 单元测试、`cargo check`、桌面开发运行。
  - Files：`lib.rs`、`Cargo.toml`、`sidecar.py`、Tauri 配置与构建脚本。

- [x] 前端动态 API 地址
  - Acceptance：Tauri 中通过 invoke 获取 sidecar 地址，Web 开发仍支持 `VITE_API_URL`/8765，所有 API 调用共享同一解析入口。
  - Verify：前端单元测试和真实桌面验收。
  - Files：`api.ts` 及测试。

- [x] 桌面安装包配置
  - Acceptance：Tauri bundle 启用，sidecar 作为外部二进制纳入产物；本机 release 构建可验证。
  - Verify：sidecar 构建、`desktop:build`。

- [x] 项目列表 API
  - Acceptance：`GET /api/projects` 返回按更新时间倒序的 `Project[]`，不含正文。
  - Verify：后端 API 测试。
  - Files：`repository.py`、`main.py`、`api.ts`、`test_api.py`。

- [x] 作品书架
  - Acceptance：启动可看到已有作品，打开后恢复工作区；退出回到书架且能再次打开。
  - Verify：前端交互测试、真实浏览器。
  - Files：`ProjectLibraryPage.tsx`、`App.tsx`、`CreateProjectForm.tsx`、`styles.css`、`App.test.tsx`。

- [x] 导航前立即保存
  - Acceptance：输入后立即切章、进拆书库或退出，保存成功后才导航；失败不导航。
  - Verify：前端交互测试。
  - Files：`useChapterAutosave.ts`、`WorkspaceShell.tsx`、`App.test.tsx`。

- [x] 发布门验证
  - Acceptance：lint、类型、前后端测试、Web build、Rust check 全通过；浏览器控制台无错误。
  - Verify：`pnpm run verify` 和真实浏览器走查。

- [x] 完整项目归档
  - Acceptance：导出覆盖项目全部业务数据与参考原文，协议有版本和 SHA-256，恢复点不递归进入归档。
  - Verify：导出范围与校验和 API 测试。
  - Files：`archive.py`、`main.py`、后端测试。

- [x] 安全恢复为副本
  - Acceptance：只接受 256 MiB 内、固定白名单和精确列结构的合法归档；所有 ID/引用重映射；绝不覆盖原作品。
  - Verify：完整往返、篡改拒绝、事务回滚测试。
  - Files：`archive.py`、`main.py`、后端测试。

- [x] 项目恢复点
  - Acceptance：可创建、列表并从压缩快照恢复新副本；列表不加载正文。
  - Verify：数据库迁移和恢复点 API 测试。
  - Files：`database.py`、`models.py`、`archive.py`、后端测试。

- [x] 书架归档与恢复体验
  - Acceptance：书架可下载归档、导入作品副本、创建与恢复快照，过程有禁用、成功与失败反馈。
  - Verify：前端交互测试和真实浏览器走查。
  - Files：`ProjectLibraryPage.tsx`、`App.tsx`、`api.ts`、契约、样式与测试。
