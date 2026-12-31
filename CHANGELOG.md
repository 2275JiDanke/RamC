# 更新日志

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 风格，版本号采用 `<阶段><主>.<次>.<修订>` 形式；当前公测阶段以 `beta` 开头。

## [beta0.1.0] - 2026-12-31

首个 beta0.1 里程碑（AP189）：在 beta0.0.23 配色与主题收口之后，完成四语（简体中文 / 繁体中文 / English / 日本語）真实 GUI 全量审计与最终一轮 UI 缺陷修复，并将版本正式从 beta0.0.n 升级至 beta0.1.0。配置结构保持 v14，不新增网络、提权或进程终止路径，旧配置、规则、历史与 MCP 数据继续兼容。

### Fixed

- 欢迎向导第 4 步场景选择按钮在英 / 日长译文下被裁切：新增自绘 `_WrapTextButton`，按 `TextWordWrap` 居中换行并按宽度动态计算最小高度，保留 `checkable` / `setText` 与翻译刷新能力。
- 规则对话框在英 / 日下占位符被裁切：最小宽度 440 → 600，通配符占位符改为 `*mcp-server*`，并缩短 en / ja 的安装路径、父进程、发布者、排除关键字与受保护子进程占位符。
- 忽略名单对话框组合框固定宽度导致截断：改为最小宽度 104 + `AdjustToContents`；列表条目改按 `split_entry` 的类别本地化拼接，`Path · …` / `パス · …` 不再残留英文。
- 英文启动项页 `Command / Location` 表头被裁切：初始化与语言切换时按当前字体重新计算列宽，表头宽度余量增加。
- 日文设置规则表表头贴边与优先级按钮折行错乱：表头余量 28 → 40；优先级标签与上移 / 下移 / 撤销排序移入独立折行容器。
- 日文磁盘清理页标题折成两行：ja 译文改为 `ディスククリーンアップ`。
- 帮助卡片英文长词被从中间拆开：按最长单词宽度自适应选择标题字号，加大卡片内边距并避免单词内断行。
- 历史代价图与清理结果自绘空态漏翻：接入四语目录并新增 `i18n_catalog_ui_aw.py`（`No cleanup records with cost data yet` / `No readback curve yet` 等四语）。
- 英文磁盘清理页警告混入中文 Windows `OSError`：新增系统错误短语映射，非 zh-CN 下统一本地化为 zh-TW / en / ja。
- 修复 GitHub Actions Release 工作流无法找到 `python` 的问题：`release.yml` 将 `setup-python` 注入的解释器路径显式传给 `release_all.ps1`；发布脚本支持 `-PythonExe` 传命令名或路径，并回退到激活虚拟环境、常见安装目录与 PATH。
- 修复 GitHub Actions 管理员令牌环境下的测试兼容性：`tests/conftest.py` 默认将 `is_admin` 固定为普通用户分支（提权专项用例仍可在用例内覆盖），避免清理与告警安全分支在 CI runner 上整批跳过；版本资源测试改为验证生成器输出，不再依赖被 `.gitignore` 忽略的本地 `version_info.txt`。
- 补全源码运行环境说明与依赖获取方式：新增 `requirements-dev.txt` 与 `tools/setup_dev_env.ps1`（自动创建 `.venv` 并安装依赖，支持 `-Dev` / `-CheckOnly` / `-PythonExe`），`start.bat` 优先使用 `.venv`；中英文 README 与 `docs/DEVELOPMENT.md`、`CONTRIBUTING.md` 写明 Python 3.11+（推荐 3.13 x64）及各依赖清单的适用范围。

### Changed

- 版本号由 `beta0.0.23` 升级至 `beta0.1.0`：同步 `app/core/constants.py`、`installer/_build_version.py`、`pyproject.toml`、`version_info.txt`、中英文 README、企业部署与威胁模型文档、SBOM / 漏洞报告、Scoop / winget 分发清单。
- 重写中英文 README 与 `docs/RELEASE_NOTES.md`：按 beta0.0.1 到 beta0.1.0 的实际功能变化整理升级说明，更正内置规则数量与首启向导描述；移除反馈群二维码图片及对应资源文件，只保留 QQ 群号与 Telegram 链接，应用内社区提示同步更新为四语。

### Verified

- 新增 `tests/test_beta010_locale_ui.py` 6 项回归（欢迎场景按钮换行、规则对话框四语占位符、忽略名单条目与下拉宽度、启动项表头、磁盘警告本地化、自绘空态翻译）全部通过。
- 真实 Windows GUI 四语全页面审计（控制台 / 记录 / 启动项 / 磁盘清理 / 设置 / 帮助 / 欢迎向导 / 规则与忽略名单对话框）除英文界面显示真实注册表路径含中文目录名外全部为 0 命中。
- 四语 i18n 审计 0 issue；`tools/preflight.py --fast` 7 步全部通过；全量 pytest `2214 passed, 6 skipped`（1 warning，约 13 分 22 秒）；`tools/release_all.ps1` 全部 13 步通过并产出 `release/vbeta0.1.0/` 四包与 `SHA256SUMS.txt`，同时同步 `packaging/scoop/ramc.json` 与 `packaging/winget/.../beta0.1.0/` 清单。

## [beta0.0.23] - 2026-12-31

界面细化与主题丰富版本（AP188）：新增 8 套精选配色主题与配色画廊，未点「应用」即可在外观预览中即时查看；同时修复真实多语言 GUI 走查发现的占位符截断、侧栏换行、规则表右侧列溢出、日文磁盘警告残留中文与运行页签提示不一致等问题。

### Added

- **精选配色主题**：`ui.tokens.THEME_PALETTES` 提供墨白（默认）、霓虹紫、蔷薇粉、珊瑚橙、琥珀金、青柠绿、薄荷绿、极光青 8 套完整配色，每套同时定义主色、浅 / 深色高亮点与极轻表面染色（`ui.theme_palette`，配置版本仍为 14，旧配置缺省自动按墨白读取）。
- **配色画廊控件**：`PaletteGallery` 4 × 2 自绘卡片，每张带迷你窗口预览、译名、主色 hex 与主色 / 高亮双色点；支持悬停、键盘焦点、方向键 / Home / End 导航、空格 / 回车选中及四语无障碍名称与说明；下方保留自定义颜色十六进制输入。
- **草稿实时预览**：外观预览画布改用按未应用草稿构造的临时 `Tokens`，点击主题卡片或调整明暗 / 风格后，无需点「应用」即可预览背景染色与仪表高亮色。
- **首启外观联动**：首次启动向导选主题色时同步写入对应 `ui.theme_palette`（自定义色记为 `auto`），自动选择仍为墨白。

### Fixed

- 修正英文侧栏「等待首次扫描」文案过长导致 `5s` 被挤到第二行；缩短为 `Scan pending · every {sec}s`。
- 修正设置页搜索框在英 / 日 / 繁中下占位符尾字被截断（增加最小宽度余量）、自定义颜色输入框 `#RRGGBB` 被挤压（加宽到 116）、字体下拉与本地更新源目录占位符过长（精简译文）、规则搜索占位符过长（精简译文）。
- 修正日文磁盘清理页警告横幅残留简体中文：磁盘扫描的动态警告改由四语模板逐条翻译后再展示；英文下警告分隔符改为 `; `。
- 修正规则表在默认 1280 窗口下「进程名 / 命令行关键字」列把「限值 MB / 来源」挤出视口：内容列按剩余宽度加权分配并设上限，完整文本仍保留 tooltip。
- 修正「运行」分区提示仍写「常规、监控、清理、维护」与页签「基本 / 告警 / 清理 / 维护」不一致的问题（四语同步）。
- 配色画廊补全四语条目（新增 `i18n_catalog_ui_au.py`、`i18n_catalog_ui_av.py`），并修正日文长主题名在卡片中被省略号截断的问题。

### Verified

- 新增 `tests/test_beta0023_palette_gallery.py` 10 项；四语 i18n 审计、Ruff、Mypy、静态守卫、无障碍审计全部通过；全量 pytest `2208 passed, 6 skipped`；`tools/release_all.ps1` 13 步全部通过并产出 `release/vbeta0.0.23/` 四包与校验清单；真实 GUI 四语截图走查结果见 `docs/RELEASE_NOTES.md`。

## [beta0.0.22] - 2026-12-31

配色收敛（AP187）：按用户反馈撤回 beta0.0.21 的电光蓝默认方案，恢复「黑白为主」的墨白主色，并用参考截图取色的紫色高亮点负责视觉重心；简约主题表面改为暖调中性黑白，经典微光与自定义主色保持原样。

### Added

- **参考图取色紫色高亮点**：新增 `ui.tokens.SPOT_LIGHT = #7C3AED` / `SPOT_DARK = #C4B5FD`，用于简约墨白下的仪表弧线与液面、实时状态胶囊、软底标签、设置卡片图标、焦点环与数据图表；只做高亮点缀，不改变主按钮、导航选中胶囊、页签与开关的黑白基调。
- **配置迁移 v14**：`CONFIG_VERSION = 14`。beta0.0.21 自动写入过默认电光蓝 `#2563EB` 的配置统一回收为墨白 `#18181B`，避免老用户升级后仍停留在被否决的蓝色界面；其他自定义主色保持不变。
- **beta0.0.22 回归测试**：新增 `tests/test_beta0022_mono_violet_theme.py` 6 项，覆盖默认墨白与预设清理、暖调表面、紫色高亮点色相 / 对比度、经典与自定义配色兼容、QSS 落点、分段控件黑白选中像素与仪表 / 状态胶囊紫色像素、v14 配置迁移。

### Changed

- **暖调黑白表面**：简约主题浅色改为 `#F6F5F4` 页面底 + `#FFFFFF` 表面 + `#F1F0EE` 次级面，深色改为 `#0E0D0C` / `#191817` / `#232120`；所有表面红通道不低于蓝通道，去除上版的冷蓝底色，正文 / 弱文字 / 边框继续满足 WCAG 对比度。
- **预设与默认值**：默认主色恢复墨白 `#18181B`，主色预设移除电光蓝，首位恢复「墨白」、紧随「霓虹紫」`#7C3AED`；首次启动自动选择、设置草稿默认值、外观预览标题与恢复默认文案、简中 / 繁中 / 英文 / 日文四语文案同步更新。
- **高亮落点重构**：导航选中胶囊保持黑白实心并在左侧增加紫色小竖条；外观预览仪表、历史释放量、报告 / 归因 / 趋势 / 回退图表重点色统一改用 spot；语义色调整为青绿 / 琥珀 / 玫红（`#0F766E|#2DD4BF`、`#B45309|#FBBF24`、`#DC2626|#FB7185`），与参考图辅助色一致。
- **经典微光兼容**：经典风格下 spot 与 accent 同源，微渐变、柔光与墨白配色保持不变；用户自定义非墨白主色时 spot 跟随 accent。
- **安装器提示**：状态提示色改为紫色 `#7C3AED`，首装提示文案改为通用的大内存应用说明。

### Verified

- 新增 / 更新主题与配置测试通过；四语 i18n 审计、Ruff、Mypy、静态守卫与无障碍审计通过；全量 pytest 与发布链结果见 `docs/RELEASE_NOTES.md`。
- 真实 Windows GUI 截图走查：浅色与深色控制台、设置页均确认黑白主调、暖灰表面与紫色高亮点层次清晰，仪表、卡片图标、状态胶囊、外观预览与导航指示条均正确着色。

## [beta0.0.21] - 2026-12-31

高饱和配色重设计（AP186）：修正简约主题默认主色为墨白导致整屏偏灰的问题，默认改用高饱和「电光蓝」，并强化选中态、仪表、卡片图标与关键数值的视觉高亮；经典微光保留不变。

### Added

- **高饱和默认主色**：默认主题色改为电光蓝 `#2563EB`（`ui.tokens.DEFAULT_ACCENT`），主色预设首位调整为电光蓝，墨白 `#18181B` 仍作为可选预设保留；首次启动自动选择、设置草稿默认值与外观预览同步更新。
- **配置迁移 v13**：`CONFIG_VERSION = 13`，旧版本中仍停留在默认墨白 `#18181B` 的配置自动迁移到电光蓝，用户主动选择过的其他主色保持不变；配置结构兼容。
- **beta0.0.21 回归测试**：新增 `tests/test_beta0021_vivid_theme.py`，覆盖默认主色高饱和校验、冷调中性表面、分段控件选中态实心主色像素、卡片图标 / GlassWell 令牌、默认主色读写与对比度。

### Changed

- **简约风中性表面去灰**：浅色改为冷调微蓝底 `#F5F7FB` + 纯白表面 `#FFFFFF` + `#EEF2F8` 次级面，深色改为冷蓝黑 `#0B0F17` / `#151B28` / `#1D2637`；正文与弱文字保持 WCAG AA 对比度。
- **高亮落点强化**：导航选中胶囊、主按钮、开关、仪表弧线与中心数值、进度条、设置页页签、分段控件选中段统一使用实心高饱和主色；主视觉卡片加入极淡主色底与主色描边；设置卡片图标改为淡主色底 + 主色图标；`GlassWell` 指标块改为纯表面以增强层次。
- **状态高亮**：实时状态胶囊、软底标签与简中 / 繁中 / 英文 / 日文相关默认文案同步更新为电光蓝描述。
- **保留经典微光**：微渐变与柔光样式、墨白配色和经典风格下的仪表中性色保持不变，可在外观设置自由切换。

### Verified

- 新增与更新主题测试 46 项通过；四语 i18n 审计、Ruff、Mypy、静态守卫与无障碍审计通过；全量与发布链结果见 `docs/RELEASE_NOTES.md`。
- 真实 Windows GUI 截图走查：浅色 / 深色仪表盘与设置页均确认主色为饱和电光蓝，选中态、按钮、仪表、卡片图标与分段控件高亮清晰。

## [beta0.0.20] - 2026-12-30

视觉风格与自身内存优化（AP185）：新增默认的「简约」原生扁平风，保留原「经典微光」作为可切换风格；同时优化前台背景缓存与后台驻留页面占用，继续 beta 通道。

### Added

- **双视觉风格**：新增 `ui.theme_style`（`minimal` 默认 / `classic` 经典微光），外观设置页新增「界面风格」分段开关与搜索索引，并同步简中 / 繁中 / 英文 / 日文四语文案与预览说明。
- **简约风配色**：浅色采用 `#F8F9FA` 背景 + `#FFFFFF` 表面 + `#202124` 正文，深色采用 `#131314` / `#1E1F20` / `#E3E3E3`，只保留清晰高亮色和细边，去掉氛围底色；两套风格浅 / 深 / 高对比均通过 WCAG 对比度审计。
- **beta0.0.20 回归测试**：新增 `tests/test_beta0020_theme_memory.py`，覆盖默认主题、双风格无渐变 / 有渐变、四风格对比度、界面风格暂存、简约背景不缓存整页位图、隐藏页面卸载与按需重建、未应用草稿保护。

### Changed

- **默认视觉**：默认主题从浅渐变 / 玻璃柔光切换为简约扁平风；原视觉效果完整保留为「经典微光」，可在外观设置一键切回。
- **去渐变与柔光**：卡片、侧栏高亮、导航胶囊、分段控件、Toast、帮助折叠卡、主按钮与进度条在简约风下改为纯色填充与发丝边；`ConsoleBackdrop` 不再缓存整页背景位图。
- **后台页面休眠**：窗口隐藏到托盘后释放非当前懒加载页面（历史 / 设置 / 帮助 / 启动项 / 磁盘），下次访问按需重建；当前页及带未应用外观草稿的设置页保留。
- **后台工作集维持**：隐藏状态下的扫描结束 600ms 后追加一次工作集修剪，周期修剪从 60 秒收紧到 30 秒，并跳过隐藏时的设置页状态控件刷新（露头补回）。

### Verified

- 新增测试通过；主题 / 无障碍 / 懒加载定向回归通过；全量验证与四语 i18n 审计随后执行。
- 本地实测：经典微光下前台平台初始约 194 MB、完整页面约 231 MB；简约风约 185 MB / 223 MB；完整页面隐藏并释放非当前页后私有提交约 134 MB，工作集修剪到 5 MB 以内（短时读数）；托盘长期工作集仍受扫描与系统调度影响。
- 配置结构版本保持 12，`ui.theme_style` 为带默认值的增量配置键；不新增网络、提权或进程终止路径，旧配置与规则继续兼容。

## [beta0.0.19] - 2026-12-30

代码自查与质量收口（Phase Q / AP-184）：按审计清单复核静态卫生、线程与 Qt 生命周期、配置边界、安全边界、兼容性与测试健康度，修复确认缺陷并补齐回归；继续 beta 通道，版本保持 `beta0.0.n`。

### Fixed

- **后台扫描生命周期**：`AppDiscoveryDialog` 后台扫描线程改用 `async_bridge.emit_if_alive` 安全回报，并增加扫描代次校验；窗口销毁后不再向已删除桥接对象 emit 产生二次异常，重新扫描时旧线程的迟到结果也不会覆盖新结果。
- **首启保护事务性**：`onboarding.protect_process()` 合并规则与守护键为一次落盘，保存/写键失败时同时回滚新建的自建规则与守护三键；并遵守 `MAX_RULE_ENTRIES` 上限，避免 `save=False` 路径绕过容量检查。
- **MCP 守护目标回滚**：`mcp_service.set_focus_target()` 在无进程名规则分支保存失败时，回滚 `guard.target_rule_ids` / `guard.mode` / `guard.enabled`，不再留下“返回失败但内存已开启守护”的半提交状态。
- **配置列表边界**：加载/写入时限制 `cleanup.skip_rule_ids`（512×128 字符）、`cleanup.skip_until`（512 项）、`cleanup.protected_process_names`（256×128 字符）、`meta.schedule_log`（200 条且仅保留对象），超长或损坏配置不再放大启动、清理判定与保存成本。
- **设置搜索**：搜索高亮改为在原文定位区间后逐段 HTML 转义，查询 `amp`/`lt` 等不再命中 `&amp;`/`&lt;` 实体内部破坏富文本；查询统一截断至 128 字符并设置输入框 `maxLength`；连续跳转到不同目标时立即清除上一个目标的背景高亮，修复 1.2 秒内连跳两次旧高亮永久残留的问题。

### Added

- **Phase Q 回归测试**：新增 `tests/test_beta0019_audit_phase.py`（8 项），覆盖搜索高亮/超长查询/连跳高亮清理、配置列表边界、首启保护回滚与规则容量、MCP 回滚、发现对话框过期结果与关闭取消。

### Verified

- 全量 pytest、`tools/preflight.py --fast`（7 步）、四语 i18n 审计、静态守卫、MCP/规则/在线更新等关键测试与 `tools/release_all.ps1` 发布链通过；不新增配置键或网络能力，旧配置、规则、清理历史与 MCP 集成继续兼容。

## [beta0.0.18] - 2026-12-30

文件与界面流畅性优化专项（Phase P / AP-183）：测量先行，减少卡顿、无谓 IO/CPU 与重复计算，保持清理、守护、规则与 MCP 行为不变，继续 beta 通道。

### Added

- **性能探针**：新增 `tools/perf_probe.py`，在隔离配置目录与离屏 Qt 中测量主窗口构建、设置页首次帧/完整完成/最大卡顿、分区与运行子页签切换、滚动帧耗时、规则表加载、主题应用、诊断导出、800 文件磁盘扫描与 MCP 状态调用，输出可对比 JSON。
- **Phase P 回归测试**：新增 `tests/test_beta0018_perf_phase.py`（8 项），覆盖 HoverGuard 子树清理与过滤器摘挂、主题应用后过滤器恢复、设置分区防抖写盘、按卡片分片完整构建、退出时丢弃未安装延迟设置页、磁盘禁止路径预计算安全边界、诊断脱敏缓存与性能探针可用性。

### Changed

- **设置页分片**：延迟构建由“按运行页签整组”拆为“按单个设置卡片”分片，每片构建后让出事件循环；规则表仍在最后一片构建，避免首次切页一次性长时间阻塞。
- **设置分区写盘**：切换设置分区不再同步 JSON dump+fsync，改为复用 400ms 合并写盘定时器（内存立即生效，关闭/退出前有 `closeEvent` 与 `MainWindow._quit` 兜底）。
- **主题与挂载热路径**：应用 QSS 与首次挂载设置页期间临时摘挂应用级 `HoverGuard` / `WheelGuard` 事件过滤器，`finally` 立即恢复，避免 Qt 整表 polish 时数万次 Python 回调。
- **HoverGuard**：收到 `Hide` 时只清理被隐藏的子树，不再每次切页遍历全部顶层窗口控件；窗口失焦、应用失活、弹窗/菜单弹出仍执行整窗清理。
- **规则表重建**：预计算字体与颜色对象，复用 `_load_rules` 整表填充，期间屏蔽 itemChanged 信号并暂停重绘，完成后恢复并刷新统计与文件状态。
- **磁盘扫描**：`DiskCleanScanner` 构造时预计算规范化后的禁止精确路径、受保护子树、Windows 敏感根、程序目录白名单与允许系统清理根集合；扫描热路径用纯字符串前缀判断替代重复 `normpath/commonpath` 与 env 解析。
- **诊断导出**：缓存脱敏 token 列表与平台摘要，避免逐字段重复调用 `Path.home()` / `getpass.getuser()` / `socket.gethostname()` / `platform.platform()`（Windows 上会触发 WMI）；脱敏替换顺序与结果保持不变。
- **生命周期稳健性**：关闭/退出时取消尚未安装的延迟设置页并忽略其完成信号，避免窗口销毁后回调访问已释放占位控件；通知中心删除卡片后的滚动恢复改为回调时读取当前滚动条，避免列表清空/重建后访问已释放 `QScrollBar`。

### Verified

- Phase P 探针对比（3 轮中位数）：设置页首次完整 582.2 → 499.5 ms（-14.2%），打开最大卡顿 217.8 → 148.7 ms（-31.7%），分区切换周期 65.5 → 42.1 ms（-35.8%），运行子页签周期 56.9 → 46.7 ms（-18.0%），规则表加载 19.0 → 14.9 ms（-21.2%），主题应用 1277.4 → 730.8 ms（-42.8%），诊断导出 70.2 → 33.3 ms（-52.5%），800 文件磁盘扫描 324.7 → 36.5 ms（-88.8%）；滚动最大帧耗时仍低于 32 ms 目标。
- 新增测试 8 项通过；全量 pytest、`tools/preflight.py --fast`、四语 i18n 审计与发布链通过；不新增配置键，旧配置与规则继续兼容。

## [beta0.0.17] - 2026-12-30

一轮 UI 优化专项（Phase U / AP-182）：只调整视觉、交互与响应式布局，不新增清理/守护功能，保持 beta 通道。

### Added

- **自动折行布局**：新增 `app/ui/components/flow.py`（`FlowLayout` 与 `make_flow_host`），规则、更新、在线、备份、清理、守护、信任中心、MCP 配置复制等工具条按钮组在窄窗/大字号下自动折行。
- **分段控件响应式**：`Segmented` 改为逐段按文案宽度分配，新增 `wrap_columns` 多行模式；运行页四个子页签在 160% 字号下改为 2×2 排布；`GlassTabMenu` 提供真实 `sizeHint/minimumSizeHint` 并随字号自适应高度。
- **设置页响应式重排**：顶部导航与搜索框在宽度不足时自动上下堆叠；外观页双列在窄窗（逻辑宽度 < 1040）或 130% 以上字号自动切换为单列；搜索框最小宽度按当前语言占位文字计算；滚动内容与视口宽度保持一致。
- **控制台/侧栏适配**：`ConsoleHeader` 垂直结构并在无操作时隐藏空操作簇；`SettingRow` 在 130% 以上字号自动上下堆叠；趋势/归因卡片、Agent 卡片头部与工具栏、内存构成卡、引导卡与状态栏文本支持换行或分行；侧栏底部状态与权限胶囊不再被裁切。
- **交互与视觉统一**：`GooeyNavDock` 指示器改为平滑位移/尺寸插值，跨行切换时不再被鼠标悬浮高亮遮挡；`DawnTiltSlider` 拇指与 `GlassTabMenu` 浅色胶囊改用令牌色；大字号下收起重复的分区/运行页提示，把纵向空间留给设置内容。
- **回归测试与验收截图**：新增 `tests/test_beta0017_ui_phase.py`（9 项）；`scratch/ui_review/` 归档前后对比与 4 语言 × 2 主题 × 100%/160% × 4 页共 64 张真实字体截图及 4 张联系表（不进入发行包）。

### Fixed

- 修复 160% 字号下英文/简中/繁中/日文设置页顶部搜索框、页签与设置卡片横向裁切或超出滚动视口的问题。
- 修复外观页双列在 980×640 下将右侧卡片裁切的问题；修复滚动宿主未随视口收缩造成的右侧 12px 裁切。
- 修复控制台简单模式压力胶囊在 160% 字号下文字上下被裁切、侧栏底部状态与权限胶囊被裁切的问题。
- 修复趋势卡与归因卡头部在大字号下撑宽卡片、归因证据标题不换行的问题；修复引导卡提示文本不换行。
- 修复大字号下运行页四个子页签横向排布溢出及搜索框无法显示完整占位提示的问题。

### Verified

- `tests/test_beta0017_ui_phase.py` 9 项通过；全量 pytest、`tools/preflight.py --fast`、四语 i18n 审计与发布链通过。
- 4 语言（zh-CN / zh-TW / en / ja）× 2 主题（light / dark）× 100% / 160% 字号 × 980×640 真实字体截图走查：控制台、设置外观、运行维护、规则页均无横向裁切或关键控件遮挡。

## [beta0.0.16] - 2026-12-30

四语言全量适配审计与收口（Phase L / AP-181），面向简体中文、繁体中文、英文与日文。

### Added

- **四语审计文档**：新增 `docs/I18N_AUDIT.md`，记录审计范围、方法、结果、修复项与已知限制。
- **四语回归测试**：新增 `tests/test_beta0016_i18n_audit.py`（7 项），覆盖静态审计、分隔符、动态拼接、首启向导、主窗口实时切换、设置页搜索/MCP/开机延迟。
- **语言感知列表拼接**：`app/core/i18n.py` 新增 `list_separator()` 与 `join_list()`，英文使用英文逗号分隔，中文/繁体/日文使用顿号。
- **四语言目录补齐**：新增 `app/core/i18n_catalog_ui_at.py`（11 条），补齐控制台引导步骤、托盘不可用提示、静音/选中清理 tooltip、跳过与保护摘要等动态文案。

### Fixed

- **首启向导返回按钮**：修复 `WelcomeDialog` 切换语言后「上一步」按钮未重译的问题；五步标题与静态控件现可即时重译。
- **控制台引导步骤**：英文模式下前两条引导步骤此前因仅存在整句目录键而保留中文，现拆分为独立目录条目并随语言切换动态重刷。
- **动态提示**：修复托盘不可用提示、帮助页返回按钮 tooltip、静音 tooltip、选中清理 tooltip、跳过摘要等英文模式下的中文残留。
- **列表分隔符**：替换记录页、设置页、核心结果解释与模型占用视图中的硬编码顿号，英文模式不再出现中文标点。
- **核心动态消息**：学习/守护保护摘要与一键优化跳过说明改用本地化模板与语言感知拼接。

### Verified

- `tools/i18n_audit.py`：目录 key 2640 个、字面量调用 1557 处、问题 0。
- 四语言离屏界面走查英文模式无中文回退（仅保留原生语言名与实际 exe 路径）。
- 4 语言 × 浅/深色 × 100%/160% 字号 × 980×640 共 32 张真实字体截图存档；160% 布局基线问题记录并转入 Phase U。
- 全量测试、`tools/preflight.py --fast` 与发布链通过。

## [beta0.0.15] - 2026-12-29

本地 stdio MCP Server 与 Agent 集成（Phase M / AP-179、AP-180）。配置 schema 新增 `integrations` 节（`integrations.mcp_enabled=false`、`integrations.mcp_allow_control=false`），旧配置自动补默认值并继续兼容；配置版本保持 12。

### Added

- **本地 MCP Server**：新增 `app/mcp_server.py`（`python -m app.mcp_server`）与 `RamC --mcp` 入口，仅通过标准输入/输出按行交换 JSON-RPC 2.0，不监听端口、不联网；入口默认关闭，开启后默认只读。
- **只读工具（5 个）**：`ramc_get_status`、`ramc_list_managed_apps`、`ramc_explain_process`、`ramc_preview_cleanup`、`ramc_get_guard_status`；同时提供 `ramc://status`、`ramc://guard`、`ramc://managed-apps` 只读资源。
- **受控写工具（2 个，需二次授权）**：`ramc_trim_background` 只执行安全 L1 后台工作集整理（遵守跳过名单、保护名单、守护目标、前台 PID、场景避让与电池策略）；`ramc_set_focus_target` 只接受已存在规则或运行中的进程名。所有调用（含被拒绝）写入本地有界 `mcp_audit.jsonl`。
- **安全与隐私边界**：工具仅返回结构化摘要，不回传命令行、可执行文件路径或文件内容；写工具不接受任意命令、路径或裸 PID；stdout 只输出 JSON-RPC，启动日志走 stderr/文件。
- **设置页集成**：设置 → 运行 → 维护 → 关于与信任新增「Agent 集成（MCP）」卡片，含总开关、写权限开关（关闭总开关时同步撤销）、启动命令、当前权限、Claude Desktop / Cursor / VS Code 配置一键复制与最近 3 条审计；新增 `app/core/i18n_catalog_ui_as.py` 四语补充。
- **测试**：新增 `tests/test_beta0015_mcp_integration.py`（23 项），覆盖配置默认关闭、协议握手/错误处理、stdio 纯净性、只读工具、预览过滤、写工具许可与安全闸门、审计、CLI 路由、四语与设置页控件。

### Changed

- **MCP 规则文案合并（AP-179）**：规则编辑弹窗与建规则向导共用 `app/ui/rule_condition_text.py` 的同一份 MCP 命令行识别说明；规则/规则包既有 `mcp` 字段继续保留兼容。盘点结论见 `scratch/MCP_INVENTORY.md`。
- 关于与信任页描述统一说明「规则里的 MCP 识别」与「RamC 自身 MCP 服务」的区别。

### Verified

- 新增 23 项 MCP 集成测试；`tools/preflight.py --fast` 7 步全通过；发布链生成 `release/vbeta0.0.15/`。

## [beta0.0.14] - 2026-12-29

首启向导 2.0（Phase D / AP178）。配置 schema 新增 `meta.onboarding_version` 字段（旧配置默认 0），旧用户引导状态与旧配置继续兼容。

### Added

- **五步首启向导**：首次打开按「界面语言 → 外观个性化 → 常驻与启动 → 使用场景与安全预设 → 首个动作」完成配置；每一步都有「跳过这一步」「自动选择」，并保留「仅关闭这次弹窗」「以后不再弹出」。
- **语言即时预览**：语言步骤选择后立即切换向导自身语言（中 / 繁 / 英 / 日），完成前不写入配置；取消或选择「跳过这一步」会恢复原语言。
- **外观与常驻草稿**：外观步骤支持跟随系统 / 浅色 / 深色、主题色预设、紧凑 / 标准 / 舒适密度、80%–160% 字号；启动步骤明确列出开机自启、开机隐藏主窗口、托盘、关闭驻留与启动延迟 30 秒的推荐值。
- **场景自动推荐**：根据本机已安装/运行应用发现结果（优先 24 小时缓存）按内存权重推荐场景，支持五场景与「暂不选择」；动作页提供「保护当前前台应用并开启自动守护」「先安全整理一次」「先看看界面」。
- **事务式应用引擎**：新增 `app/core/onboarding_flow.py` 的 `OnboardingDraft` / `apply_onboarding_draft`，所有选择暂存在草稿，最后一步一次性写入；保存失败、企业策略拦截或开机自启注册表失败会完整回滚配置与注册表，并在向导内联显示错误；回滚失败会提示到设置页核对。
- 新增 `app/core/i18n_catalog_ui_ar.py` 四语补充与 `tests/test_beta0014_onboarding_wizard.py`。

### Changed

- 首启向导完成时记录 `meta.onboarding_version=2`，同时兼容 `meta.onboarded` / `adaptive_prompt_done` / `welcome_notice_dismissed`；旧用户只要已引导或已选择不再弹出，不再重复弹完整向导。
- 主窗口在向导完成后按需同步语言、主题与设置页控件状态，不重启即可生效。

### Verified

- 新增 15 项向导测试，覆盖五步导航、语言预览与取消恢复、自动选择、逐步跳过、场景推荐、事务保存、保存失败回滚、开机自启失败回滚与注册表复位、内联错误和四语界面。
- `tools/preflight.py --fast` 7 步全通过；四语审计通过；发布链生成 `release/vbeta0.0.14/`。

## [beta0.0.13] - 2026-12-29

内置大内存应用档案扩容与本机发现向导（Phase C / AP176–AP177）。配置版本保持不变，旧配置、规则与历史数据继续兼容。

### Added

- **内置应用档案库扩容**：`HEAVY_APP_RULES` 从 49 个扩展至 125 个，覆盖 AI/本地推理（LM Studio、Ollama、Docker Model Runner）、IDE/开发（Android Studio、Eclipse、Qt Creator、STM32CubeIDE、Zed、Sublime Text、Notepad++、RustRover、Aqua）、工程计算/EDA（Ansys、SOLIDWORKS、AutoCAD、Altium Designer、Vivado、Quartus、LabVIEW、Proteus、Multisim、LTspice、KiCad、FreeCAD）、办公（LibreOffice、ONLYOFFICE、Adobe Acrobat、Foxit）、浏览器（Brave、Opera、Vivaldi、Arc、360 安全/极速、QQ 浏览器、夸克、搜狗、UC）、网盘（腾讯微云、坚果云、PikPak、Dropbox、Google Drive、MEGAsync、Syncthing）、通讯（Telegram、Discord、Slack、LINE、WhatsApp）、游戏与启动器（Dota 2、PUBG、Apex、守望先锋、崩坏 3、绝区零、鸣潮、Minecraft 启动器、Roblox、Rockstar、Battle.net、EA app、Ubisoft Connect、Riot Client）、创作（DaVinci Resolve、Blender、Unity、Unreal Engine、剪映、Figma、Inkscape、GIMP、Krita）、虚拟化（VMware、VirtualBox、Android Emulator、QEMU）。
- **发现本机大内存应用（AP177）**：规则页新增「发现本机大内存应用」入口，后台线程只读扫描运行中进程（按进程树聚合工作集/峰值）与卸载注册表 / App Paths 已安装程序，匹配内置档案并提示「已添加 / 可一键添加 / 自定义候选」；支持分类筛选、全选可添加 / 全部取消、添加所选、冲突预检与 24 小时结果缓存。
- 新增 `app/core/app_discovery.py`、`app/ui/app_discovery_dialog.py`、`app/ui/settings_discovery.py`、`app/core/i18n_catalog_ui_aq.py` 与 `tests/test_beta0013_app_discovery.py`。

### Security

- 浏览器、办公通讯、网盘同步、游戏反作弊、容器虚拟化、直播等共享宿主档案保持 `auto_trim_allowed=False`，发现结果默认不勾选自动清理；自定义候选需用户二次确认，默认 `auto_trim=False`、`builtin=False`。
- 扫描不提权、不联网、不递归遍历全盘、不解析可执行文件内容；注册表与进程枚举异常逐项捕获，10 秒超时取消后台扫描，最多展示 200 条候选。

### Verified

- 新增 `tests/test_beta0013_app_discovery.py`，覆盖 126 档案 schema/唯一性/共享宿主保护、进程树聚合与阈值、禁用规则重新启用、自定义候选添加、冲突提示、缓存 TTL/损坏/取消、四语目录与离屏对话框流程。
- `tools/preflight.py --fast` 全通过；四语审计通过；全量 pytest 通过；发布链生成 `release/vbeta0.0.13/`，发布清洁检查 0 issue。

## [beta0.0.12] - 2026-12-29

设置页模糊搜索与设置交互收口（Phase B / AP174–AP175）。配置版本保持不变，旧配置、规则与历史数据继续兼容。

### Added

- **设置页全局模糊搜索**：标题栏新增搜索框（`Ctrl+F` 或 `/` 聚焦），支持中 / 繁 / 英 / 日同义别名、繁简折叠、错字与乱序匹配；结果按相关度排序并显示标题高亮、面包屑，以及「高级模式可见」「由企业策略管理」徽标；回车 / 点击跳转到对应分区与运行子页，滚动到目标并短暂高亮 1.2 秒。
- 新增 `app/core/settings_search.py`（纯逻辑索引与匹配）、`app/ui/settings_search.py`（搜索框 / 结果面板 / 跳转）、`app/core/i18n_catalog_ui_ap.py`（四语补充）与 `app/ui/settings_scene_confirm.py`。

### Fixed

- **场景预设误触**：一键套用场景模式前弹出确认框，取消时回滚分段控件到当前预设；「自定义」无需确认。
- **设置值控件滚轮误改审查**：对 `settings*.py` 全量核查并记录到 `scratch/BETA_0_0_12_SCROLL_AUDIT.md`；下拉框、数值框与滑块均受 `wheel_guard` 或控件自身滚轮事件保护，未发现遗漏的未保护即改控件。
- **搜索面板生命周期**：搜索结果每次重建新建控件，关闭 / Esc 清空结果列表，不复用旧 `itemWidget`。

### Verified

- 新增 `tests/test_beta0012_settings_search.py`，覆盖四语关键词 / 错字 / 乱序 / 繁简、UI 跳转与高亮、高级模式提示与自动切换、策略徽标、空态提示、四语重译、场景预设确认与真实事件循环重建；更新控件生命周期护栏以允许设置搜索结果新建控件。
- `tools/preflight.py --fast` 全通过；四语审计通过；全量 pytest 通过；发布链生成 `release/vbeta0.0.12/`，发布清洁检查 0 issue。

## [beta0.0.11] - 2026-12-29

设置交互与界面可读性修复（Phase A / AP170–AP173）。配置版本保持不变，旧配置、规则与历史数据继续兼容。

### Fixed

- **开机后延迟开始监控**：设置项由看起来像文本框的 `QSpinBox` 改为预设档位下拉（不延迟 / 30 秒 / 1 分钟 / 3 分钟 / 5 分钟 / 10 分钟），旧配置的非标准值动态显示为「自定义（当前 N 秒）」；保存失败自动回滚。
- **外观设置误触与卡顿**：主题明暗、主色、字体、字号、密度、动效、仪表与高对比统一改为「暂存 → 应用 / 重置」，拖动与切换时不再反复写盘和整树换肤；新增应用级滚轮保护，滚轮经过下拉框、数值框和滑块时只滚动页面。
- **任务栏 / 窗口图标发黑**：图标前景色按 WCAG 对比度自动兜底，浅色主题默认主色下不再出现近黑闪电叠在近黑底板上；重新生成 `ramc.ico`。
- **侧栏高亮冲突与悬浮残留**：导航栏悬浮底改由 dock 统一绘制，选中胶囊动画期间不绘制悬浮高亮；新增全局 hover 清理器，在弹窗、切页、隐藏、失焦与禁用时清理标准控件和自绘控件的残留高亮。

### Added

- 新增 `app/ui/settings_draft.py`、`app/ui/wheel_guard.py`、`app/ui/hover_guard.py`、`app/ui/settings_boot.py` 与四语补充目录 `app/core/i18n_catalog_ui_ao.py`。
- 新增 `tests/test_beta0011_phase_a.py`，覆盖开机延迟下拉、外观草稿、滚轮保护、图标对比度与 hover 清理。

### Changed

- `app/ui/settings.py` 保持结构预算（≤900 行），启动相关交互拆入 `app/ui/settings_boot.py`。
- 同步版本号、发布说明、威胁模型、漏洞报告、SBOM 与分发清单至 `beta0.0.11`。

### Verified

- `tools/i18n_audit.py`：2536 catalog keys，0 issues。
- `tools/preflight.py --fast` 全通过；全量 pytest 通过；发布链生成 `release/vbeta0.0.11/`，发布清洁检查 0 issue。

## [beta0.0.10] - 2026-12-25

深度自用候选：代码自查、缺陷修复与稳定性打磨。配置版本保持为 12，不新增功能入口；旧配置、规则、历史与跳过数据全部兼容。

### Fixed

- **负载感知缓存命中丢活跃应用**：`WorkloadMonitor.read()` 在 2.5 秒缓存命中时仍用本轮进程状态更新 `ActivityTracker`，仅当活跃应用变化时才替换缓存，2 秒高频扫描下活跃应用持续时间可正常推进。
- **自身 CPU 占用恒为 0%**：新增持久进程计数 `SelfUsageMeter`（先建立基线再读取），并保留语言切换 / 手动刷新前的上次扫描耗时。
- **结果解释误报跳过名单**：新增 `active_skip_names()`，只有真正参考跳过名单的清理（一键优化 / 进入场景前整理 / 定时清理）才记录其中当时正在运行的应用名，避免未运行或本轮未参考的名单项出现在结果解释中。
- **诊断预览与实际包不一致**：未启用扫描时预览不再列出 `scan.csv`；勾选且扫描成功时包内始终写入 `scan.csv`（0 个受管进程也写表头），与预览保持同源。
- **诊断预览复选框文本转义**：新增 `safe_text.button_text()`，复选框用 `&` 助记符转义替代 HTML 实体，避免 `&` 被吞或显示异常。

### Added

- **自身预算软降级**：新增 `SelfBudgetState`。自身 CPU 或单次扫描耗时连续 2 次超出预算后进入默认 180 秒软降级窗口：扫描间隔 ×2（限制在 10–60 秒），暂停趋势与归因写入，到期自动恢复；不修改用户配置，不影响核心守护、手动清理与告警；内存超预算仅在设置页 / 诊断展示，不触发降级。
- 新增 `tests/test_beta0010_self_audit.py`（11 个回归用例）。

### Changed

- `MainWindow._run_cleanup` 新增 `respect_skip_list` 参数，仅一键优化、进入场景前整理与定时清理传入 `True`；同步更新 `tools/selftest_live.py` 与 `tests/test_ui_smoke.py` 的桩签名。
- 同步版本号、发布说明、威胁模型、漏洞报告、SBOM 与分发清单至 `beta0.0.10`。

### Verified

- `tools/preflight.py --fast` 全通过（Ruff lint / format、Mypy app/tools、Mypy installer、i18n audit、static guard、a11y audit）。
- 全量 pytest 通过；发布链生成 `release/vbeta0.0.10/`，发布清洁检查 0 issue。

## [beta0.0.9] - 2026-12-25

阶段 6：负载感知、低配模式与结果解释。配置版本保持为 12，旧配置、规则与历史数据全部兼容；新增配置项均有默认值。

### Added

- **负载感知守护信号（AP154）**：新增 `app/core/workload.py`（`WorkloadSample` / `ActivityTracker` / `WorkloadMonitor`）；守护新增 `workload_aware`、`pause_on_audio`、`pause_on_battery` 配置，支持负载忙碌、音频播放、电池供电与信号缺失（fail-closed）暂停原因；告警通道在负载忙碌或信号失败时跳过自动清理与 L1 自动回收。
- **工作时段与游戏时段避让（AP155）**：新增 `app/core/time_policy.py`，支持 HH:MM 起止、跨午夜、仅工作日生效；设置页新增工作 / 游戏时段开关与时间输入；主窗口到期定时清理顺延并通知。
- **低配 / 省电模式与自身占用（AP156）**：新增 `monitor.low_spec_mode`、`monitor.own_cpu_budget_pct`、`monitor.own_memory_budget_mb`、`monitor.scan_time_budget_ms`；低配模式扫描间隔降档（隐藏窗口再降档）、关闭趋势与归因记录、侧栏动画 0 ms；设置页展示自身占用与预算对照并支持刷新。
- **结果解释卡与本地价值报告（AP157）**：`outcome` 新增跳过数量 / 跳过名称 / 跳过原因解释 / 24 小时限时跳过建议；结果卡展示跳过原因并提供限时跳过按钮（`config.set_cleanup_skip(..., days=1.0)`）；周报 / 历史新增价值解释并注入 Markdown / HTML 报告与 `skip_names` 记录。
- **诊断包导出前预览（AP158）**：新增 `diagnostic.PreviewItem`、`diagnostic.preview_items()`（13 项）与 `build_pack(..., include=...)` 按勾选过滤；新增 `DiagnosticPreviewDialog` 逐项勾选并标记含路径 / 用户名条目。
- 新增四语补充目录 `app/core/i18n_catalog_ui_an.py` 与回归测试 `tests/test_beta009_workload_lowspec.py`。

### Changed

- 设置页动态文案重算新增 `refresh_own_usage`，自身占用模板占位符取消格式说明以便语言切换后按模板反查重译。
- 同步版本号、发布说明、威胁模型、漏洞报告、SBOM 与分发清单至 `beta0.0.9`。

### Verified

- `tools/preflight.py --fast` 全通过（Ruff lint / format、Mypy app/tools、Mypy installer、i18n audit、static guard、a11y audit）。
- 全量 pytest 通过；发布链生成 `release/vbeta0.0.9/`，发布清洁检查 0 issue。

## [beta0.0.8] - 2026-12-25

阶段 5：应用档案 v1、大众高频档案、守护目标选择器与未识别进程一键受管。配置版本保持为 12，旧 `rules.json` 与旧字段兼容。

### Added

- **应用档案 schema v1（AP149）**：补充 `publishers` / `signature_publishers` / `protected_children` / `auto_trim_allowed` / `suggested_scene` / `profile_source` / `profile_version`；分类扩展到 12 类；`signature_publishers` 采用 fail-closed 匹配，读不到签名主体时不命中。
- **大众高频档案首批（AP150）**：内置 49 个应用档案，覆盖 JetBrains、Visual Studio、MATLAB、Keil、Adobe、Chrome / Edge / Firefox、Office / WPS、微信 / 钉钉 / QQ / 飞书 / 腾讯会议 / Zoom、Steam / Epic / WeGame / 游戏、Docker / WSL、网盘、OBS / 直播姬；共享宿主、反作弊、数据库、编译工具与容器/虚拟化默认 `auto_trim_allowed=false`。
- **守护目标选择器升级（AP151）**：支持搜索、分类筛选、已守护分组 / 内存 / 最近使用 / 名称排序、只看已守护与「守护当前前台窗口」；前台识别失败时给出可操作提示。
- **未识别高内存进程一键受管（AP152）**：控制台未识别卡片新增「一键设为受管应用」，直接创建含进程名、安装路径关键字、分类与子进程合并选项的规则；重复进程给出已收录提示。
- **档案包校验与隐私检查（AP153）**：新增 `app/core/app_profile_pack.py`、`tools/export_profile_pack.py` 与 `docs/APP_PROFILE_PACK_V1.md`；支持档案包生成、SHA-256 完整性校验、本机路径/密钥隐私检查、原子写入与签名块结构校验（仅标注 `present_unverified`）。
- 新增四语补充目录 `app/core/i18n_catalog_ui_am.py`。

### Changed

- `alert_manager` 自动清理增加 `auto_trim_allowed` 门禁；规则对话框改用 12 分类并提供受保护子进程输入与共享宿主自动清理禁用提示；`rules_store` 支持新字段持久化，`Config.add_rule` / `add_rules` 自动补齐档案默认字段。
- 新增 `tests/test_beta008_profiles_guard.py`（12 个用例），覆盖档案 v1 字段、共享宿主不自动清理、签名主体 fail-closed、受保护子进程、自动清理门禁、旧规则兼容、档案包生成/校验/篡改/隐私/签名结构、选择器筛选排序与前台守护成功/失败提示；同步版本断言测试。
- 同步版本号、发布说明、威胁模型、漏洞报告、SBOM 与分发清单至 `beta0.0.8`。

### Verified

- `tools/preflight.py --fast` 全通过（Ruff lint / format、Mypy app/tools、Mypy installer、i18n audit、static guard、a11y audit）。
- 全量 pytest 通过；发布链生成 `release/vbeta0.0.8/`，发布清洁检查 0 issue。

## [beta0.0.7] - 2026-12-25

阶段 4：去 Agent 化文案、简单/高级体验模式与首启三步向导。配置版本保持为 12，旧配置键与旧字段全部兼容。

### Added

- **简单 / 高级体验模式（AP145）**：新增 `ui.experience_mode`（默认 `simple`）。简单模式只保留内存压力、受保护应用、安全整理、自动守护开关与结果解释；高级模式保留归因、趋势、本地模型、企业策略、监控与告警、扫描性能、场景避让、定时清理、备份、自检与诊断包。切换只影响显隐，不改动任何清理、守护或阈值配置。
- **首启三步向导（AP146）**：欢迎弹窗改为“选择使用场景 → 确认安全预设 → 保护当前应用或先安全整理”三步流程，覆盖学习办公、开发编程、设计创作、工程仿真、游戏娱乐五类场景；保留“仅关闭这次弹窗 / 以后不再弹出”契约；完成后写入 `meta.onboarded` 与 `meta.onboarding_action`，并可在设置 → 外观 → 体验模式中切换模式。
- **简单模式控制台**：新增「简单模式」卡片，展示压力状态、当前受保护应用、安全整理按钮、自动守护开关与上次整理结果解释；简单模式下隐藏原来的上手三步卡、归因卡、趋势卡与本地模型卡，避免与首启向导重复打扰。
- **阈值口语化（AP147）**：设置页与帮助页补充「系统内存用到多少时提醒我 / 单个应用最多用多少 / 空闲多久后自动整理 / 多久检查一次」与旧配置字段的映射说明；术语与旧键说明四语言同步。
- 新增 `app/core/onboarding.py`、`app/ui/welcome_dialog.py`（三步重写）与四语补充目录 `app/core/i18n_catalog_ui_al.py`。

### Changed

- **去 Agent 化（AP144）**：控制台、托盘、设置页、规则对话框、告警卡片、历史/报告、帮助页与 `pyproject.toml` 描述统一改为「受管应用 / 应用规则 / 单个应用限值」等表述；保留旧配置键、内部数据模型与升级兼容。
- 设置页体验模式显隐逻辑拆分到 `settings_appearance.py`，`settings.py` 保持在模块行数预算内。
- 新增 `tests/test_beta007_onboarding_modes.py`（12 个用例），覆盖模式默认值与持久化、场景应用、受管应用保护（内置与自定义）、首启 cleanup/protect 流程、阈值映射整段四语翻译、控制台简单/高级显隐与守护开关、设置页模式切换与去 Agent 文案；同步版本断言测试。
- 同步版本号、发布说明、威胁模型、漏洞报告、SBOM 与分发清单至 `beta0.0.7`。

### Verified

- `tools/preflight.py --fast` 全通过（Ruff lint / format、Mypy app/tools、Mypy installer、i18n audit、static guard、a11y audit）。
- `tools/a11y_audit.py`：17 套调色板、340 项检查、0 失败；`tools/ui_snapshot.py` 三套主题截图回归通过。
- 离屏真实控件走查：首启三步、简单模式控制台、设置体验模式卡片截图确认无截断/遮挡，关键路径文案为中文与四语目录一致。

## [beta0.0.6] - 2026-12-24

阶段 3：信任中心、签名更新清单接入层、分发与发布可信度门禁。配置版本保持为 12。

### Added

- **关于与信任（AP139）**：设置 → 运行 → 维护新增「关于与信任」卡片与「重新检测」按钮，展示版本、构建类型、真实 Authenticode 签名状态（`valid` / `not_signed` / `source` 等）、更新来源与受信公钥数量、生效策略、用户数据目录、隐私声明与诊断包内容说明；四语与无障碍名称同步。
- **签名更新清单支持（AP140）**：在线更新支持发现并校验 Release 中的可选 `update-manifest.json`，核对发布者签名、版本、资产哈希和大小；验签失败时删除已下载安装包并返回 `manifest_status="invalid"`；无清单时明确标注仅 SHA-256 校验。新增 `tools/make_update_manifest.py` 生成与验证脚本。
- **分发校验（AP141）**：新增 `tools/verify_distribution.py` 校验 winget 三份 YAML、Scoop 清单、下载 URL、SHA-256 与敏感路径；新增 `docs/DISTRIBUTION.md`。
- **英文文档最小集（AP142）**：新增 `README.en.md`、`docs/en/INSTALL.md`、`docs/en/SECURITY_PRIVACY.md`、`docs/en/TROUBLESHOOTING.md` 以及 `.github/ISSUE_TEMPLATE/` 模板。
- **发布可信度门禁（AP143）**：新增 `tools/trust_center_snapshot.py` 与 `tools/verify_release_trust.py`，并将分发清单生成与校验、信任中心截图走查、可信度检查并入 `tools/release_all.ps1`。

### Changed

- 新增 `tests/test_beta006_trust_distribution.py`（11 个用例），覆盖信任中心签名状态与四语界面、签名清单验证/篡改/未受信密钥/无清单场景、分发清单校验与发布可信度门禁；同步版本断言测试。
- 同步版本号、发布说明、威胁模型、漏洞报告、SBOM 与分发清单至 `beta0.0.6`。

### Known limitations

- 发布包当前为 `NotSigned`；缺少真实 Authenticode 证书、离线发布私钥与 winget 上游审核，Release 未提供签名更新清单。
- 未提供签名更新清单时，在线更新仍以 HTTPS 与同一发布页的 `SHA256SUMS.txt` 为信任根。

## [beta0.0.5] - 2026-12-24

安全封板 II：文件系统、工具链与鲁棒性。修复 beta0.0.3 安全审计中剩余的 2 个 Medium（M-3、M-4）与 7 个 Low（L-1~L-7），不引入界面功能，配置版本保持为 12。

### Security

- **M-3 策略部署脚本加固（AP133）**：`deploy_policy.ps1` 改用 Known Folder 定位公共应用数据与系统目录，不再信任环境变量；源文件一次读入内存后在内存缓冲完成校验、签名匹配与发布，避免校验与复制之间被替换；写入采用临时文件 + 原子替换，源与目标逐级拒绝重解析点并校验管理员属主 / ACL；`-Remove` 与 ADMX 分支执行同等检查。
- **M-4 发布脚本工具解析（AP134）**：`sign_release.ps1` 通过 Known Folder 定位 Windows Kits 并逐级校验父链属主与重解析点；`build_intunewin.ps1` 移除环境变量 / PATH / Downloads 自动解析，必须显式传入 `-IntuneTool` 并校验 SHA-256 与签名，输出目录与 staging 拒绝联接与不可信属主。
- **L-1 静态守卫补齐（AP135）**：`static_guard.py` 扩充敏感写入模块、`os.unlink/remove/rmdir/rename` 与 `shutil.rmtree/move` 破坏性目标检查、PATH 取值传播与保守告警、`os.popen` / `subprocess.getoutput` / `shell` / asyncio 子进程、PowerShell 变量间接调用 / `Start-Process` / `cmd /c` / `Get-Command`，并覆盖 `installer/` 与 `.cmd/.bat`；移除 `_normalize` 白名单；显式 `Qt.RichText` 动态文本必须逐段 `html.escape`；仓库脚本与 UI 已按新规则修复，官方扫描 0 issue。
- **L-2 / L-3 访问拒绝与私有目录（AP136）**：单实例令牌目录改用 Known Folder + 仅当前用户 DACL；私有临时文件使用 owner-only SDDL；`startup_items`、`policy` GPO 读取、`backup`、`schedule_task` / `watchdog` 区分“不存在”和“访问被拒”，权限错误显式失败且不覆盖既有清单；备份复用 `safe_fs`，计划任务临时文件移入私有目录。
- **L-4 守护与扫描鲁棒性（AP137）**：前台窗口 / 锁屏探测失败时本轮守护 fail-closed 暂停且不产生动作；只有清理任务被接受后才提交配额与冷却，执行失败或拒绝时回滚；扫描缓存不复用 `create_time == 0` 的命令行结果；`config.json` 的 `agents.rules` 复用规则归一化并限制条数与长度。
- **L-5 / L-6 / L-7 发布门禁与更新总时限（AP138）**：CI 工作流声明 `permissions: contents: read` 并通过环境变量传递、校验 ref；发布清单改为双向比对并拒绝重复条目；发布清洁检查从收集阶段排除 `.env` / `.pem` / `.key` 等敏感后缀，超大文件、UTF-16 或解码失败按失败处理而非跳过；版本号与仓库 HTTPS 地址严格校验；便携包按白名单收集；在线更新检查与下载加入总 deadline、可取消事件与 `finally` 状态清理。

### Changed

- 新增 `tests/test_beta005_security_hardening.py`（21 个用例），覆盖 AP133–AP138 的脚本静态约束、静态守卫正反例、权限错误、守护提交回滚、规则限界、发布门禁与更新截止时间；同步既有静态守卫、无障碍与版本收口测试。
- 同步版本号、发布说明、威胁模型、漏洞报告与分发清单至 `beta0.0.5`。

### Known limitations

- 发布包当前为 `NotSigned`，Windows SmartScreen 可能提示未知发布者。
- 在线更新仍以 HTTPS 与同一发布页的 `SHA256SUMS.txt` 为信任根，尚无独立代码签名。
- 阶段 3 及之后的信任中心、签名接入层、去 Agent 化与简单模式尚未开展。

## [beta0.0.4] - 2026-12-23

安全封板 I：提权与更新边界。修复 beta0.0.3 安全审计中的 2 个 High（H-1、H-2）与 4 个 Medium（M-1、M-2、M-5、M-6），不引入新功能，保持现有界面与配置兼容（配置版本仍为 12）。

### Security

- **H-1 在线更新提权信任链（AP127）**：管理员实例一律拒绝在线检查、下载与安装更新，并提示退出管理员实例或使用本地签名更新通道；安装交接脚本在启动安装器前复算安装包 SHA-256，不一致立即非零退出；应用更新前以安全文件句柄流式复核哈希；机器级安装先经提权 PowerShell 将安装器复制到 `Program Files\RamC\update\runtime` 并在管理员目录复核哈希后运行；下载、校验清单、解压、helper 脚本与日志全部经 `safe_fs` 独占/原子写入，拒绝符号链接、重解析点与硬链接。
- **H-2 提权实例信任用户配置（AP128）**：`guard` 纳入企业策略 schema；管理员实例忽略用户目录 `guard.*` 配置（仅采用企业策略明确管理的键或默认值），禁用游戏场景联动；提权时忽略用户限值参数与 `rules.json` 的 `auto_trim` 自动清理，仅采用策略明确管理的自动清离开关；`eco.apply_to_processes` 在提权实例直接拒绝；管理员清理仅允许当前会话且完整性级别不高于自身的进程，探测失败一律 fail-closed；设置页守护状态显示已忽略用户配置的提示。
- **M-1 清理链路绑定 PID 创建时间（AP129）**：扫描期为每个进程记录 `create_time`；守护、告警、（一键优化、选中清理、定时清理、CLI `--trim`）统一传递 `(pid, create_time)`；缺失/`<=0` 的裸 PID 与身份不一致目标一律拒绝；执行前与执行后均复核创建时间，防止扫描后 PID 复用误清。
- **M-2 诊断包与趋势读取安全加固（AP130）**：诊断包改为内存构造 zip 后经 `safe_fs` 原子写入，复用目标路径与提权 ACL 校验；趋势报告以只读方式打开趋势库；`rules.json`、峰值与会话文件、有界 JSON 读取统一拒绝符号链接、重解析点与硬链接；`diagnostic.py` 与 `scene_snapshot.py` 纳入静态守卫敏感写入模块。
- **M-5 仓库与外链来源白名单（AP131）**：GitHub `owner/repo`、QQ 群号与 Telegram 链接严格白名单校验；打包态忽略环境变量覆盖；在线更新 API、资产与重定向仅允许 `api.github.com` 与 GitHub 发布资产主机；发布页链接必须属于当前仓库；软件内打开外链仅允许 `https` 且主机限定 `github.com` / `t.me` / `qm.qq.com`，拒绝带凭据链接与自定义端口。
- **M-6 安全文件底座（AP132）**：`safe_fs` 在打开、读取与原子替换路径检查硬链接计数（`st_nlink > 1` 拒绝），Windows 句柄路径同步校验；原子替换前为旧文件建立备份，替换后置校验失败时回滚旧文件或清理新文件，避免留下异常目标。

### Changed

- 在线更新安装确认框明确说明启动安装器前会再次复算安装包 SHA-256；管理员实例在设置页禁用在线安装按钮。
- 四语目录补齐管理员实例忽略用户配置提示与安装前哈希复核说明（简体中文 / 繁體中文 / English / 日本語）。
- 新增 `tests/test_beta004_security_hardening.py` 回归覆盖 H-1 / H-2 / M-1 / M-2 / M-5 / M-6；适配既有清理、诊断、规则与在线更新测试。
- 同步版本号、发布说明、威胁模型与分发清单至 `beta0.0.4`。

### Known limitations

- 发布包当前为 `NotSigned`，Windows SmartScreen 可能提示未知发布者。
- 本版本仅完成阶段 1（安全封板 I）；M-3、M-4 与低危项在后续 beta0.0.5 处理，详见 `scratch/ROADMAP_NEXT_PHASES.md`。
- 在线更新仍以 HTTPS 与同一发布页的 `SHA256SUMS.txt` 为信任根，尚无独立代码签名；GitHub 仓库或发布账号被攻破时无法同时保护安装包与校验清单。

## [beta0.0.3] - 2026-12-23

受众扩展与性能守护版本。把「AI Agent 专用」扩展为通用「受管应用」概念，内置常见大内存软件档案；将原游戏模式升级为可保护任意进程的「性能守护 / 全局压制」模式，并补齐分类筛选、设置卡、CLI 与四语。

### Added

- **受管应用档案**：内置 MATLAB、PyCharm、CLion、IntelliJ IDEA、VS Code、Visual Studio、Keil µVision、Adobe Photoshop / Illustrator / Premiere Pro / After Effects / Lightroom / Media Encoder 等大内存应用规则，带分类（agent / ide / engineering / creative / other）。
- **规则匹配优先级**：规则新增 `priority`（-100..100），`first_match` 按优先级排序；Cline / Roo 规则 priority=10，优先于通用 VS Code 的 `code.exe` 规则，避免扩展宿主被吞并。
- **按受管应用自动清理**：规则新增 `auto_trim`、`trim_skip_foreground`、`trim_idle_sustain_sec`，超限且 CPU 持续空闲时自动回收，前台默认跳过；可在规则编辑对话框中配置。
- **性能守护引擎**：新增纯逻辑 `MemoryGuardEngine` 与 `GuardService`。守护目标（任意受管应用，可多选）完全不限制；目标运行时按单应用上限 / 全局压制总额回收其他应用工作集，具备滞回、冷却、指数退避、每轮 / 每分钟限流、会议 / 锁屏暂停与可解释阻塞原因。仅执行 L1 EmptyWorkingSet，不结束进程、不注入、不做 Job Object / 驱动级硬上限。
- **全局压制模式**：除守护目标外的全部进程纳入统一预算；超额时按后台优先、最大占用优先回收。
- **设置卡与仪表盘**：设置页新增「性能守护」卡（启用开关、模式、目标清单、从运行进程添加受管应用、单应用 / 全局上限、前台宽限、游戏场景联动、运行状态与停止按钮）；全局模式首次开启有二次确认；仪表盘新增守护状态横幅与分类筛选；未识别大内存进程按钮改为「设为受管应用」。
- **CLI**：新增 `--guard-status [--json]`，只读输出守护配置、有效状态、目标与上限。
- **游戏场景联动**：已配置守护目标且通过「进入游戏前整理一次」进入 gaming 场景期间，自动把守护视作启用（不改持久化配置），退出场景自动恢复。

### Changed

- 仪表盘标题、副标题、搜索与未识别进程提示从「Agent」统一调整为「受管应用」，保留已识别 Agent 的兼容行为。
- 配置版本升至 12（自动迁移旧配置并补全规则默认字段）；旧规则默认 `category=agent`、`priority=0`、`auto_trim=false`、`trim_skip_foreground=true`、`trim_idle_sustain_sec=60`。
- 四语目录补齐受管应用、性能守护、分类筛选文案（简体中文 / 繁體中文 / English / 日本語）。

### Known limitations

- 性能守护为「软预算」：仅回收闲置工作集，不承诺硬上限，不终止进程。
- 发布包当前为 `NotSigned`，Windows SmartScreen 可能提示未知发布者。

## [beta0.0.2] - 2026-12-23

性能、流畅度与工程标准化版本。重点降低启动、切页、扫描回调与表格渲染路径的主线程开销，并补齐发布前自动门禁。

### Added

- **统一性能基准与回归门禁**：新增 `tools/perf_ui.py` 与 `tests/baselines/perf_baseline_v0_0_2.json`，覆盖主窗口构造、启动后事件循环滞后、50 / 150 / 300 Agent 仪表盘同步、五个页面首帧 / 首次可操作耗时、可见与隐藏窗口稳态切页、四语切换与扫描回调。
- **统一预检与发布清洁检查**：新增 `tools/preflight.py`（`--fast` / `--full` / `--release`）、`tools/check_release_clean.py`，统一 Ruff / 格式 / mypy / i18n / 静态守卫 / 无障碍 / 测试 / 性能 / 版本一致性 / 源码包清洁度检查；补充英文 locale、重定向管道 UTF-8、8.3 短路径与环境等价回归测试。
- **启动任务错峰队列**：启动后 0–3 秒的策略检查、趋势刷新、本地模型探测、忽略提示、欢迎弹窗、周期定时器与自动更新检查统一进入 `StartupTaskQueue` 排队，同名任务去重。
- **惰性页面导入**：历史、设置、帮助、启动项、磁盘与通知中心页面按需导入，冷启动不再加载非首屏页面模块。
- **扫描上下文下沉**：把内存快照、前台场景与电池状态采集移入 `ScanService` 工作线程，随扫描结果回传 GUI。
- **趋势 / 归因后台写入**：新增单线程 `TrendWriter` 队列，扫描链路趋势采样与归因事件不再同步写 SQLite；写入完成后按需刷新可见卡片。

### Changed

- **仪表盘渲染优化**：按整页签名和行级签名跳过无变化渲染，只同步变化行；「清理」按钮改由 delegate 按需绘制与命中，排序不再重建控件；过滤与列表配置复用索引并关闭不必要动画。
- **切页体验优化**：首次切换重页面先显示轻量占位页，再异步分片构建；设置页分片填充；历史 / 启动项 / 磁盘页刷新延迟并节流；首帧不再等待完整页面构造。
- **语言切换优化**：只立即翻译当前可见页与可见对话框，隐藏页记脏标记并在切入时补译；四语切换往返耗时明显下降。
- **首屏查询延后**：趋势 / 归因卡的首次 SQLite 查询延后到窗口可见且首屏任务执行后；主题应用在延迟阶段跳过趋势查询。
- **工作集修剪避让**：隐藏后的自身工作集修剪改由可取消单次定时器调度；扫描进行中跳过本轮并 1.5 秒后重试，窗口可见或退出时停止重试。
- **图标生成减负**：PIL 图像直接转 `QPixmap` 并缓存窗口 / 托盘图标，大图标降低超采样倍率。
- **省内存账本缓存**：`EcoStore.load()` 增加基于路径、修改时间、大小与 inode 的内存缓存，写入后主动失效。
- 非控制台页面的扫描结果只打脏标记，切回控制台时一次性补画；侧栏页脚与设置页规则状态避免重复 `setText` / `setStyleSheet`。
- 同步 README、发布说明、安装器版本资源与依赖清单；Winget 清单许可证字段修正为 `Apache-2.0`。

### Performance

- 主窗口构造中位数约 **150 ms → 96 ms**（下降约 36%）。
- 启动后事件循环最大滞后约 **40 ms**（目标 ≤ 80 ms）。
- 150 Agent 无变化同步约 **0.99 ms**，显示值变化同步约 **4.38 ms**；扫描回调可见约 **1.92 ms**、隐藏约 **0.15 ms**。
- 页面首帧约 **1.65–3.31 ms**，首次完整可操作均 ≤ **400 ms**；可见窗口六页稳态切换一轮约 **36 ms**；四语切换往返约 **17 ms**。
- 清理 / 监控 / 历史 / 周报 / 规则包 / 磁盘清理 / 启动项 / 四语界面 / CLI / 在线更新等既有功能与安全边界保持不变。

### Known limitations

- 发布包当前为 `NotSigned`，Windows SmartScreen 可能提示未知发布者。
- 未包含代码签名证书、官方 winget / Scoop 仓库提交与真实域控 / Intune 环境验证。
- 回收站清理存在极窄的句柄替换窗口，详见 `docs/THREAT-MODEL.md`。

## [beta0.0.1] - 2026-12-21

首个公开测试发行版。

### Added

- **在线更新系统**：安装版在「设置 → 运行 → 维护 → 软件更新」中可联网检查 GitHub Releases、下载安装包并按 `SHA256SUMS.txt` 校验 SHA-256，确认后退出并由独立安装脚本静默覆盖安装、自动重启；自动检查仍只提示、不自动下载或安装。
- **便携版 / 单文件版更新边界**：只提示新版本并提供「打开 GitHub 发布页」跳转，不支持应用内替换。
- **GitHub 项目与反馈入口**：设置页提供 GitHub 项目主页、问题反馈（Issues）、QQ 群、Telegram 群与打赏支持按钮；项目地址、默认 QQ 群号（`121280571`）与默认 Telegram 群链接（`https://t.me/RamC_11223`）集中在 `app/core/project_links.py`，支持 `RAMC_GITHUB_REPO`、`RAMC_FEEDBACK_QQ_GROUP`、`RAMC_FEEDBACK_TELEGRAM_URL` 等环境变量覆盖；QQ 群与 Telegram 群二维码展示在 README「反馈与社区」区块。
- **首次启动欢迎弹窗**：首次打开显示功能与安全边界说明，提供「仅关闭这次弹窗」与「以后不再弹出」两个选项；后者持久化到 `meta.welcome_notice_dismissed`。
- 四语目录补齐在线更新、社区支持与欢迎弹窗文案（简体中文 / 繁體中文 / English / 日本語）。
- AI Agent 进程识别与父子进程树归组，支持内置规则与自定义规则。
- L1 工作集清理与可选 L2 系统级清理，清理前后回读并记录实测回落。
- 后台监控、托盘驻留、阈值告警、场景避让与定时清理。
- 清理历史、趋势库、周报 / 月报，以及 CSV / Markdown / HTML 导出。
- 规则模板导入导出、规则包校验与可选 RSA 签名 / 组织信任链。
- 六类白名单磁盘缓存清理（默认回收站）与启动项影响评估 / 可恢复禁用。
- 本机 Ollama / LM Studio / ComfyUI 只读状态视图。
- 本地模型卡仅访问 `127.0.0.1`，不经过系统代理、不跟随重定向。
- 简体中文、繁體中文、English、日本語四语界面与运行期切换。
- 命令行扫描、清理、导出、诊断包、问题现场快照、策略与规则包合规报告。
- 便携数据目录 `--data-dir` 与环境变量 `RAMC_DATA_DIR`，以及 `ramc://` 规则包导入链接。
- 完整构建链：单文件 exe、便携目录版、自建安装器、源码包与 `SHA256SUMS.txt`。

### Changed

- 软件更新卡片重组为「在线更新（GitHub Releases）」「社区与支持」「本地签名更新源（离线 / 企业内网）」三个区块；原有本地更新源、验签、暂存 / 应用 / 回滚与 CLI 能力保持不变。
- 更新通道稳定版在 beta 构建上没有稳定版本时回退接收测试版更新，确保 beta 版本可以收到后续更新。
- 同步更新版本资源、README、发布说明、安装器与依赖清单。
- 命令行与自检工具在英文 Windows 或重定向管道下统一按 UTF-8 输出，避免中文提示触发编码异常。
- 提权清理实例正确识别属主为 `BUILTIN\Administrators` 的用户临时目录，避免管理员终端下误跳过可清理缓存。
- 安装器不再把 Windows 8.3 短路径（例如 CI runner 的 `RUNNER~1` 临时目录）误判为符号链接 / 重解析点；未捕获异常会写入 `--log` 或本地崩溃兜底日志，安装器验收脚本在缺失日志时输出路径诊断。

### Security

- 在线更新只允许 HTTPS；未配置真实仓库地址（`OWNER/REPO` 占位）时拒绝联网检查。
- 安装包必须存在发布页校验清单且 SHA-256 一致，否则拒绝并删除下载文件；所有下载与安装均需用户明确确认。
- 安装交接脚本只由安装版触发，目标为当前安装目录；便携版与单文件版在核心层同样拒绝应用内更新。
- 安全加固：路径白名单、无跟随文件写入、原子替换、重解析点拒绝、脱敏诊断包、更新与规则包签名校验。
- 默认不上传遥测、不结束进程、不读取对话内容、不连接外网。
- 机器级策略目录 ACL 校验与失败关闭；提权更新使用受保护目录与重新验签。
- 动态界面文本采用纯文本或转义，防止富文本注入。
- 签名私钥在收紧 ACL 前先确保文件属主为当前用户，兼容提权终端下默认属主为 Administrators 的情况。

### Known limitations

- 发布包当前为 `NotSigned`，Windows SmartScreen 可能提示未知发布者。
- 未包含代码签名证书、官方 winget / Scoop 仓库提交与真实域控 / Intune 环境验证。
- 回收站清理存在极窄的句柄替换窗口，详见 `docs/THREAT-MODEL.md`。

[End of file.]