"""i18n_catalog_ui_as.py - beta0.0.15 AP-180 本地 MCP 设置卡片四语补充。"""

from __future__ import annotations

from typing import Tuple

ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    (
        "Agent 集成（MCP）",
        "Agent 整合（MCP）",
        "Agent integration (MCP)",
        "エージェント統合（MCP）",
    ),
    (
        "让本地 Agent 客户端通过 stdio 调用 RamC 的状态查询与安全清理能力；"
        "入口默认关闭，开启后默认只读，写工具需单独授权并记录本地审计",
        "讓本機 Agent 用戶端透過 stdio 呼叫 RamC 的狀態查詢與安全清理能力；"
        "入口預設關閉，開啟後預設唯讀，寫入工具需個別授權並記錄本機稽核",
        "Let local agent clients call RamC status and safe cleanup tools over stdio; "
        "disabled by default, read-only when enabled, write tools need separate permission and local audit logs",
        "ローカルのエージェントクライアントが stdio 経由で RamC の状態確認と安全な整理機能を"
        "利用できます。既定では無効、有効化後も読み取り専用、書き込みツールは個別許可とローカル監査が必要です",
    ),
    (
        "启用本地 MCP 服务",
        "啟用本機 MCP 服務",
        "Enable local MCP server",
        "ローカル MCP サーバーを有効化",
    ),
    (
        "开启后允许 RamC --mcp 或 python -m app.mcp_server 通过标准输入输出提供本地 MCP 工具；"
        "不监听端口、不联网",
        "開啟後允許 RamC --mcp 或 python -m app.mcp_server 透過標準輸入輸出提供本機 MCP 工具；"
        "不監聽連接埠、不連網",
        "Allow RamC --mcp or python -m app.mcp_server to serve local MCP tools over stdin/stdout; "
        "no ports are opened and no network access is used",
        "有効にすると RamC --mcp または python -m app.mcp_server が標準入出力でローカル MCP "
        "ツールを提供します。ポートは待ち受けず、ネットワークも使いません",
    ),
    (
        "允许控制类工具（写操作）",
        "允許控制類工具（寫入操作）",
        "Allow control tools (write operations)",
        "制御ツール（書き込み操作）を許可",
    ),
    (
        "单独授权工作集整理与设置守护目标；仍受清理跳过名单、保护名单、"
        "前台与场景避让约束，所有调用写入本地审计",
        "個別授權工作集整理與設定守護目標；仍受清理略過名單、保護名單、"
        "前景與情境避讓約束，所有呼叫都寫入本機稽核",
        "Separately authorize working-set trimming and setting guard targets; cleanup skip list, "
        "protected names, foreground and scene protections still apply, and every call is audited locally",
        "ワーキングセットの整理と保護対象の設定を個別に許可します。整理スキップ、保護リスト、"
        "前面プロセスとシーン回避の制約は引き続き有効で、すべての呼び出しはローカル監査に記録されます",
    ),
    (
        "启动命令：{cmd}",
        "啟動命令：{cmd}",
        "Launch command: {cmd}",
        "起動コマンド：{cmd}",
    ),
    (
        "MCP 服务已关闭；开启后默认只读，写工具需再授权控制权限",
        "MCP 服務已關閉；開啟後預設唯讀，寫入工具需再授權控制權限",
        "MCP server is off; when enabled it is read-only until control permission is granted",
        "MCP サーバーは無効です。有効化後の既定は読み取り専用で、制御ツールには追加許可が必要です",
    ),
    (
        "MCP 已开启：只读模式（5 个只读工具）",
        "MCP 已開啟：唯讀模式（5 個唯讀工具）",
        "MCP is on: read-only mode (5 read-only tools)",
        "MCP 有効：読み取り専用モード（読み取りツール 5 個）",
    ),
    (
        "MCP 已开启：读写模式（5 个只读工具 + 2 个受控写工具）",
        "MCP 已開啟：讀寫模式（5 個唯讀工具 + 2 個受控寫入工具）",
        "MCP is on: read-write mode (5 read-only tools + 2 controlled write tools)",
        "MCP 有効：読み書きモード（読み取りツール 5 個 + 制御付き書き込みツール 2 個）",
    ),
    (
        "复制 Claude Desktop 配置",
        "複製 Claude Desktop 設定",
        "Copy Claude Desktop config",
        "Claude Desktop 設定をコピー",
    ),
    (
        "复制 Cursor 配置",
        "複製 Cursor 設定",
        "Copy Cursor config",
        "Cursor 設定をコピー",
    ),
    (
        "复制 VS Code 配置",
        "複製 VS Code 設定",
        "Copy VS Code config",
        "VS Code 設定をコピー",
    ),
    (
        "已复制 {target} 的 MCP 配置",
        "已複製 {target} 的 MCP 設定",
        "Copied {target} MCP configuration",
        "{target} の MCP 設定をコピーしました",
    ),
    (
        "最近审计：",
        "最近稽核：",
        "Recent audit:",
        "最近の監査：",
    ),
    (
        "暂无 MCP 调用审计记录",
        "暫無 MCP 呼叫稽核記錄",
        "No MCP call audit records yet",
        "MCP 呼び出しの監査記録はまだありません",
    ),
)
