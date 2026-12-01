"""生成《图数据库选型对比》Word 文档（最终部署环境：Linux）。"""

from __future__ import annotations

import datetime
from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

OUT = "output/图数据库选型对比_v2_20261102.docx"
FONT_CN = "微软雅黑"
FONT_BODY = "宋体"
HEADER_FILL = "D9E2F3"
ZEBRA_FILL = "F2F2F2"


def set_style_font(style, cn: str, size: float, bold: bool = False, color=None) -> None:
    style.font.name = "Calibri"
    style.font.size = Pt(size)
    style.font.bold = bold
    if color is not None:
        style.font.color.rgb = color
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), cn)
    rfonts.set(qn("w:ascii"), "Calibri")
    rfonts.set(qn("w:hAnsi"), "Calibri")


def shade(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def cell_text(cell, text: str, size: float = 8.5, bold: bool = False,
              align=WD_ALIGN_PARAGRAPH.LEFT) -> None:
    cell.text = ""
    paragraph = cell.paragraphs[0]
    paragraph.alignment = align
    paragraph.paragraph_format.space_before = Pt(1)
    paragraph.paragraph_format.space_after = Pt(1)
    run = paragraph.add_run(str(text))
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = "Calibri"
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT_CN)


def make_table(document, headers: list[str], rows: list[list[str]],
               widths: list[float], size: float = 8.5, header_size: float = 9) -> None:
    table = document.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    # 表头跨页重复
    header_tr_pr = table.rows[0]._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    header_tr_pr.append(tbl_header)

    for index, title in enumerate(headers):
        cell = table.rows[0].cells[index]
        cell_text(cell, title, size=header_size, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
        shade(cell, HEADER_FILL)
        cell.width = Cm(widths[index])
    for row_index, values in enumerate(rows):
        row = table.add_row()
        row_tr_pr = row._tr.get_or_add_trPr()
        cant_split = OxmlElement("w:cantSplit")  # 一行不跨页断开
        row_tr_pr.append(cant_split)
        for col_index, value in enumerate(values):
            cell = row.cells[col_index]
            cell_text(cell, value, size=size,
                      bold=(col_index == 0),
                      align=WD_ALIGN_PARAGRAPH.LEFT if col_index else WD_ALIGN_PARAGRAPH.LEFT)
            cell.width = Cm(widths[col_index])
            if row_index % 2 == 1:
                shade(cell, ZEBRA_FILL)
    document.add_paragraph().paragraph_format.space_after = Pt(2)


def para(document, text: str, size: float = 10.5, bold: bool = False, indent: bool = True,
         space_after: float = 4, color=None, align=WD_ALIGN_PARAGRAPH.JUSTIFY):
    paragraph = document.add_paragraph()
    paragraph.alignment = align
    paragraph.paragraph_format.space_after = Pt(space_after)
    paragraph.paragraph_format.line_spacing = 1.25
    if indent:
        paragraph.paragraph_format.first_line_indent = Pt(21)
    run = paragraph.add_run(text)
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = "Calibri"
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT_BODY)
    if color is not None:
        run.font.color.rgb = color
    return paragraph


def bullet(document, text: str, size: float = 10.5) -> None:
    paragraph = document.add_paragraph(style="List Bullet")
    paragraph.paragraph_format.space_after = Pt(2)
    paragraph.paragraph_format.line_spacing = 1.2
    run = paragraph.add_run(text)
    run.font.size = Pt(size)
    run.font.name = "Calibri"
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT_BODY)


def add_page_number_footer(section) -> None:
    footer = section.footer
    paragraph = footer.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run("第 ")
    run.font.size = Pt(9)
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_end)
    tail = paragraph.add_run(" 页")
    tail.font.size = Pt(9)


def build() -> None:
    document = Document()

    # 页面设置
    section = document.sections[0]
    section.page_height = Cm(29.7)
    section.page_width = Cm(21.0)
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.0)
    section.left_margin = Cm(2.2)
    section.right_margin = Cm(2.2)
    add_page_number_footer(section)

    # 样式
    set_style_font(document.styles["Normal"], FONT_BODY, 10.5)
    set_style_font(document.styles["Heading 1"], FONT_CN, 15, bold=True,
                   color=RGBColor(0x1F, 0x3B, 0x63))
    set_style_font(document.styles["Heading 2"], FONT_CN, 12.5, bold=True,
                   color=RGBColor(0x2E, 0x53, 0x8A))
    set_style_font(document.styles["Heading 3"], FONT_CN, 11, bold=True,
                   color=RGBColor(0x33, 0x33, 0x33))

    # ---------------- 封面 ----------------
    for _ in range(5):
        document.add_paragraph()
    title = document.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("图数据库选型对比与建议")
    run.font.size = Pt(28)
    run.font.bold = True
    run.font.name = "Calibri"
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT_CN)
    run.font.color.rgb = RGBColor(0x1F, 0x3B, 0x63)

    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = subtitle.add_run("面向「数据底座 + 本体（知识图谱）」的内网部署方案")
    run.font.size = Pt(14)
    run.font.name = "Calibri"
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT_CN)
    run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)

    document.add_paragraph()
    info = document.add_paragraph()
    info.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for line in [
        "最终部署环境：Linux 服务器（x86_64）",
        f"版本：v2.0      日期：{datetime.date.today().isoformat()}",
        "适用：内网离线环境 · 银行理财数据底座 · Agent 知识层",
    ]:
        run = info.add_run(line + "\n")
        run.font.size = Pt(10.5)
        run.font.name = "Calibri"
        run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT_CN)
        run.font.color.rgb = RGBColor(0x40, 0x40, 0x40)

    document.add_page_break()

    # ---------------- 一、结论摘要 ----------------
    document.add_heading("一、结论摘要", level=1)
    para(document, "最终部署环境已明确为 Linux 服务器，因此选型结论为：")
    bullet(document, "首选：NebulaGraph 3.8（Apache 2.0、Linux 原生、分布式、亿级点边、可完全离线部署）。")
    bullet(document, "备选一：Apache AGE（若团队已重度使用 PostgreSQL，可在 PG 内直接建图，运维成本最低）。")
    bullet(document, "备选二：Neo4j CE（Cypher 生态与中文资料最好，但集群需商业版，GPLv3 许可需法务确认）。")
    bullet(document, "仅原型/单机：Kùzu（嵌入式，pip 装完即用，但官方投入已收缩，长期维护有不确定性）。")
    bullet(document, "不建议：Memgraph（BSL 许可需法务评估、内存型容量受限）、RedisGraph（已停止维护）、JanusGraph（依赖 Cassandra/HBase，运维过重）。")
    para(document, "落地路线建议分三阶段：原型期以 SQLite/JSON 跑通「抽取 → 结构化 → 入库 → 查询」；"
                  "数据量上来后引入 PostgreSQL 存明细与审计；确认真需要多跳关系与图算法后，再上 NebulaGraph 做只读投影。"
                  "该路线可避免一开始就承担图库运维成本，同时保留最终演进的兼容性。")

    # ---------------- 二、需求背景 ----------------
    document.add_heading("二、需求背景", level=1)
    document.add_heading("2.1 数据来源", level=2)
    para(document, "内部 PDF、Word、PPT、Excel 资料：基金经理观点、周报/日报、个股异动、市场异动、产品资料等。"
                  "其中大量内容以扫描件/图片形式存在，需要 OCR 或视觉模型辅助抽取。")
    document.add_heading("2.2 本体结构（知识图谱）", level=2)
    para(document, "核心是「实体—关系—属性」网络，而非单表明细：")
    bullet(document, "实体：基金经理、产品、股票、行业、观点、事件、研报。")
    bullet(document, "关系：看好/质疑、持有、属于行业、提到、支撑、发布。")
    bullet(document, "属性：时间、置信度、来源文件、页码、原文摘录。")
    document.add_heading("2.3 典型查询", level=2)
    bullet(document, "一跳：某基金经理最近 3 个月看好哪些股票。")
    bullet(document, "两跳：某股票被哪些基金经理看好、这些经理还看好什么。")
    bullet(document, "多跳/路径：某行业的影响链条、关联方穿透。")
    bullet(document, "时间 + 主体组合筛选，以及图算法（中心度、社区发现）。")
    document.add_heading("2.4 非功能要求", level=2)
    bullet(document, "完全内网离线部署，不依赖外网与云服务。")
    bullet(document, "许可证合规，避免 AGPL/商业授权风险。")
    bullet(document, "可运维：团队规模小，尽量降低组件数量与调参成本。")
    bullet(document, "容量可扩展：从原型数据增长到千万级点边不需推倒重来。")

    # ---------------- 三、候选方案 ----------------
    document.add_heading("三、候选方案概览", level=1)
    para(document, "以下五款覆盖「分布式 / 单机 JVM / 内存型 / PG 扩展 / 嵌入式」五条技术路线。")

    document.add_heading("3.1 NebulaGraph 3.8", level=2)
    para(document, "定位：面向超大规模关系的分布式图数据库，Linux 原生，国内银行与互联网案例较多。")
    bullet(document, "优点：Apache 2.0；亿级点边；nGQL 支持多跳/路径查询；Python 客户端已在离线包内；中文资料多。")
    bullet(document, "缺点：metad/graphd/storaged 三类进程，运维成本高；单机可用但属于「重」部署；核心无内置图算法（需 Spark 算法包）。")
    para(document, "本项目适用性：最终部署在 Linux 服务器时，是长期方案的首选。")

    document.add_heading("3.2 Neo4j Community Edition 5.x", level=2)
    para(document, "定位：图数据库事实标准，Cypher 语言与生态最成熟。")
    bullet(document, "优点：Cypher 表达力强、APOC 生态丰富；Linux/Windows 均可跑；招聘与资料最充分。")
    bullet(document, "缺点：社区版不支持集群，单机内存受限；GPLv3 许可在对外分发场景需法务确认；需 JDK 17+。")
    para(document, "本项目适用性：若团队更看重生态与开发效率、且接受单机规模，可作为备选。")

    document.add_heading("3.3 Memgraph", level=2)
    para(document, "定位：内存优先的实时图数据库，Cypher/Bolt 兼容。")
    bullet(document, "优点：低延迟实时查询；与 Neo4j 生态部分兼容。")
    bullet(document, "缺点：BSL 1.1 许可（4 年后转 Apache 2.0），银行需法务评估；数据规模受内存限制；仅 Linux/Docker。")
    para(document, "本项目适用性：适合在线风控等实时场景，不适合作为数据底座主存储。")

    document.add_heading("3.4 Apache AGE", level=2)
    para(document, "定位：PostgreSQL 扩展，在关系库内提供 openCypher 图查询能力。")
    bullet(document, "优点：Apache 2.0；复用 PG 的备份/权限/监控体系，运维成本最低；SQL 与 Cypher 可在同一库内混用。")
    bullet(document, "缺点：openCypher 子集，功能不如专用图库完整；社区规模小；Windows 上编译扩展基本不可行（Linux 无此问题）。")
    para(document, "本项目适用性：如果最终数据底座本来就选 PostgreSQL，AGE 是「零新增运维」的图查询方案。")

    document.add_heading("3.5 Kùzu", level=2)
    para(document, "定位：嵌入式图数据库（类似图版 DuckDB），进程内运行，单文件存储。")
    bullet(document, "优点：MIT；pip 安装即用、无需服务；单机分析型查询快；适合原型与本地验证。")
    bullet(document, "缺点：不适合多写入并发与集群；2025 年官方投入大幅收缩，版本维护与长期支持存在不确定性。")
    para(document, "本项目适用性：适合开发机原型/离线验证；不建议作为生产主存储。")

    document.add_page_break()

    # ---------------- 四、横向对比 ----------------
    document.add_heading("四、横向对比", level=1)
    para(document, "说明：★ 越多表示越优；「Windows 开发机」指本机不装虚拟机时能否直接跑服务端。", size=9.5, indent=False)

    headers = ["维度", "NebulaGraph 3.8", "Neo4j CE 5.x", "Memgraph", "Apache AGE", "Kùzu"]
    rows = [
        ["许可证", "Apache 2.0", "GPLv3", "BSL 1.1（4 年后转 Apache 2.0）", "Apache 2.0", "MIT"],
        ["部署形态", "分布式三组件", "单机 JVM", "内存优先服务", "PostgreSQL 扩展", "嵌入式进程内"],
        ["Linux 支持", "★★★★★ 原生", "★★★★★ 原生", "★★★★★ 原生", "★★★★★ PG 原生", "★★★★★ wheel 支持"],
        ["Windows 开发机", "★ 需 WSL/Docker", "★★★★ zip + JDK17", "★ 需 Docker", "★★ 扩展编译难", "★★★★★ pip 即用"],
        ["离线部署", "Linux 包 + 镜像", "zip + JDK", "镜像 + 许可", "PG 安装包 + 扩展", "单个 wheel"],
        ["规模上限", "亿级（可扩展）", "千万级（单机内存）", "百万~千万（内存）", "千万级（PG 单机）", "单机亿级内（分析型）"],
        ["查询语言", "nGQL", "Cypher", "Cypher/Bolt", "openCypher 子集（嵌 SQL）", "Cypher"],
        ["Python 驱动", "nebula3-python", "neo4j", "neo4j / gqlalchemy", "psycopg2 + agtype", "kuzu"],
        ["图算法", "核心无（需 Spark 包）", "APOC/GDS（部分商业）", "内置部分", "基本无", "内置部分"],
        ["运维成本", "高（三组件调参）", "中（JVM 内存）", "中", "低（复用 PG）", "极低（单文件）"],
        ["中文资料/案例", "多", "多", "少", "少", "很少"],
        ["主要风险", "运维重、无 Windows 服务端", "集群要商业版、GPLv3", "BSL 许可、内存限制", "功能子集、社区小", "官方投入收缩"],
    ]
    make_table(document, headers, rows, widths=[2.0, 3.1, 2.8, 2.7, 3.2, 2.6], size=8)

    # ---------------- 五、加权评分 ----------------
    document.add_heading("五、加权评分（决策矩阵）", level=1)
    para(document, "评分 1–5 分，权重按银行内网场景设定（可调整）。总分 = Σ（权重 × 得分）。", size=9.5, indent=False)
    score_headers = ["评估维度", "权重", "NebulaGraph", "Neo4j CE", "Memgraph", "Apache AGE", "Kùzu"]
    score_rows = [
        ["许可证合规", "20%", "4", "3", "2", "5", "5"],
        ["规模与可扩展性", "20%", "5", "3", "3", "2", "2"],
        ["查询能力（多跳/路径）", "15%", "4", "5", "4", "3", "4"],
        ["Linux 离线部署", "15%", "5", "4", "3", "4", "5"],
        ["运维成本", "10%", "2", "4", "3", "5", "5"],
        ["生态与资料", "10%", "4", "5", "2", "2", "1"],
        ["开发体验", "10%", "3", "4", "3", "4", "5"],
        ["加权总分", "100%", "4.05", "3.85", "2.85", "3.55", "3.85"],
    ]
    make_table(document, score_headers, score_rows, widths=[3.6, 1.6, 2.4, 2.2, 2.2, 2.4, 2.0], size=9)
    para(document, "结论：NebulaGraph 以 4.05 分居首（规模与 Linux 离线部署两项满分）；Neo4j 与 Kùzu 并列 3.85，但两者分别受限于单机规模与维护不确定性；"
                  "Apache AGE 3.55 是「已有 PG」时性价比最高的折中；Memgraph 因许可与容量因素排末位。",
         size=10)

    document.add_page_break()

    # ---------------- 六、落地建议 ----------------
    document.add_heading("六、落地建议（Linux 最终部署）", level=1)

    document.add_heading("6.1 目标架构", level=2)
    para(document, "推荐「双存」结构：PostgreSQL 存明细与审计（源），NebulaGraph 存关系投影（只读，供多跳查询与图算法）。")
    bullet(document, "抽取层：PDF/Office/扫描件 → 结构化 JSON（实体、关系、属性、来源、置信度）。")
    bullet(document, "明细层：PostgreSQL 保存抽取结果、版本、审计轨迹（可追溯、可重放）。")
    bullet(document, "图投影层：按 JSON 幂等重建 Nebula 图（失败可全量重放，不影响源数据）。")
    bullet(document, "服务层：Agent 通过 nGQL 查询图、通过 SQL 查询明细，二者结果可合并。")

    document.add_heading("6.2 NebulaGraph 单机最小部署（Linux）", level=2)
    bullet(document, "方式一（推荐先试）：docker compose 起 metad / graphd / storaged 各 1 个实例，单机即可验证。")
    bullet(document, "方式二（生产）：rpm/deb 三个组件分机部署，按官方文档规划数据盘与内存。")
    bullet(document, "客户端：`pip install nebula3-python`（离线包内已含 3.8.3 wheel）。")
    bullet(document, "网络：仅内网开放 9669（graphd）与 9559/9560（metad）、9779/9780（storaged）等必要端口，不暴露公网。")

    document.add_heading("6.3 容量与硬件估算（原型 → 生产）", level=2)
    cap_headers = ["阶段", "点/边规模", "建议配置", "说明"]
    cap_rows = [
        ["原型验证", "10 万点 / 50 万边", "4C8G 单机，docker compose", "功能验证，数据可随时重建"],
        ["部门试点", "100 万点 / 500 万边", "8C16G，SSD 200GB", "开启索引，单 graphd 足够"],
        ["全行业务", "1000 万点+ / 1 亿边+", "3 台 × 16C32G，独立数据盘", "graphd 可横向扩展，storaged 按副本数规划"],
    ]
    make_table(document, cap_headers, cap_rows, widths=[2.6, 3.6, 5.6, 4.2], size=9)

    document.add_heading("6.4 三阶段演进路线", level=2)
    stage_headers = ["阶段", "存储方案", "目标", "退出条件"]
    stage_rows = [
        ["阶段一（当前）", "JSON 文件 + SQLite", "跑通抽取→结构化→查询闭环", "数据量 < 千万级且查询以单表筛选为主"],
        ["阶段二", "PostgreSQL（明细）", "落库、审计、可按条件检索", "出现多跳/路径查询需求或数据量增长"],
        ["阶段三", "PG + NebulaGraph 投影", "多跳关系查询、图算法、扩到亿级", "图查询成为核心场景"],
    ]
    make_table(document, stage_headers, stage_rows, widths=[2.6, 4.0, 5.4, 4.0], size=9)
    para(document, "该路线的好处：每一步都不需要推倒重来；阶段一/二的表结构按本体模型设计，迁移到图库时只是「点/边表 → 图投影」的映射工作。")

    # ---------------- 七、风险与对策 ----------------
    document.add_heading("七、风险与对策", level=1)
    risk_headers = ["风险", "影响", "对策"]
    risk_rows = [
        ["Nebula 三组件运维复杂", "故障排查慢、无人敢动", "先单机 docker compose；固定 3.8.x 版本；建立重建脚本与监控"],
        ["双存一致性", "PG 与 Nebula 数据不一致", "以 PG 为唯一事实源；Nebula 支持全量幂等重建；定期校验行数"],
        ["图查询性能不达标", "查询超时影响 Agent", "建索引（Tag/Edge 前缀）、限制跳数、慢查询日志调优；graphd 横向扩展"],
        ["许可证风险", "合规审查不通过", "Nebula 为 Apache 2.0，无风险；涉及 Neo4j/Memgraph 时先过法务"],
        ["开发机为 Windows 且 CPU 无 AVX2", "本地跑不了服务端", "开发机只跑客户端/原型（SQLite/Kùzu）；服务端统一在 Linux 测试环境"],
        ["数据量未达预期却上了图库", "运维成本浪费", "用阶段一/二先验证；图库按需上，不提前背负成本"],
    ]
    make_table(document, risk_headers, risk_rows, widths=[4.6, 4.2, 7.2], size=9)

    # ---------------- 八、结论 ----------------
    document.add_heading("八、结论", level=1)
    para(document, "最终部署在 Linux 服务器，推荐以 NebulaGraph 3.8 作为目标图数据库：许可证最省心（Apache 2.0）、"
                  "容量可扩展到亿级、Linux 原生且可完全离线部署，与「数据底座 + 本体」的长期规划匹配。")
    para(document, "但不建议一步到位：当前阶段先用 SQLite/PostgreSQL 跑通业务闭环，按阶段三再引入 Nebula 做只读投影。"
                  "若后续发现团队更依赖 Cypher 生态，可改用 Neo4j CE；若数据底座已确定用 PostgreSQL，Apache AGE 是最低运维成本的图查询方案。")

    # ---------------- 附录 ----------------
    document.add_heading("附录 A：五款图库关键事实速查", level=1)
    fact_headers = ["项目", "NebulaGraph", "Neo4j CE", "Memgraph", "Apache AGE", "Kùzu"]
    fact_rows = [
        ["官网", "nebula-graph.io", "neo4j.com", "memgraph.com", "age.apache.org", "kuzudb.com"],
        ["最新稳定线", "3.8.x", "5.x / 2025.x", "2.x", "1.5.x（随 PG 版本）", "0.x"],
        ["客户端语言", "C++/Java/Go/Python", "Java/Python/JS 等", "Python/Java 等", "任意 PG 驱动", "Python/C++/Rust"],
        ["是否需独立服务", "是（三组件）", "是（JVM）", "是", "否（PG 扩展）", "否（嵌入式）"],
        ["内置图算法", "无（需 Spark 包）", "APOC/GDS", "部分内置", "无", "部分内置"],
        ["分布式/集群", "支持（开源）", "仅商业版", "仅商业版", "需 Citus 等扩展", "不支持"],
    ]
    make_table(document, fact_headers, fact_rows, widths=[2.8, 2.9, 2.7, 2.5, 3.1, 2.6], size=8)

    document.add_heading("附录 B：许可证说明（供法务）", level=1)
    bullet(document, "Apache 2.0（NebulaGraph、Apache AGE）：允许商用、修改、分发，需保留版权与许可声明；内网使用无额外义务。")
    bullet(document, "GPLv3（Neo4j CE）：内部使用一般无问题；若随产品对外分发，需评估传染性与源码提供义务。")
    bullet(document, "BSL 1.1（Memgraph）：非生产用途通常免费；生产使用与「数据库即服务」场景有限制，需法务逐案确认。")
    bullet(document, "MIT（Kùzu）：最宽松，仅需保留版权声明。")

    document.add_heading("附录 C：若最终环境改为 Windows 单机", level=1)
    para(document, "结论需相应调整：Nebula/Memgraph 无 Windows 服务端，AGE 扩展在 Windows 编译困难，"
                  "届时推荐顺序为：SQLite（零依赖）→ Kùzu（嵌入式）→ Neo4j CE（zip + JDK17）。")

    document.save(OUT)
    print(f"已生成：{OUT}")


if __name__ == "__main__":
    build()
