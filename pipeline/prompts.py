"""Prompt texts. Step 0 / Step 1 / Step 2 keep the reader's original wording verbatim; additions
(scholar-pool rules, llm balance, site formatting rules, anti-hallucination material) are appended."""
from __future__ import annotations

from . import config

TOPIC_DESC = {
    "stat": ("stat（统计学与经典概念）", "统计四大期刊（AoS / JASA / Biometrika / JRSS-B）、统计方向的学者博客与精选学者论文"),
    "econ": ("econ（经济学理论与商业金融）", "经济学 Top 5 期刊、名校学者的 NBER / arXiv econ.TH 论文、高质量商业金融专栏"),
    "llm": ("llm（AI 前沿研究与高质量工业界工程博客）",
            "名校学者 / 头部实验室 / 顶会论文、NeurIPS / ICML / ICLR / COLT / ALT / JMLR 历年顶会顶刊论文（标注了 Oral / Spotlight / Poster 或高被引）、"
            "精选学者论文、学者与课题组博客、工业界技术与研究博客"),
}

# ============================================================================ Step 0: taste profile

TASTE_SYSTEM = "你是一位细心的读者研究员，只根据真实反馈记录做克制的归纳。"

TASTE_PROMPT = """下面是读者对历史文章的点赞（like）、不感兴趣（dislike）记录及简短理由。
请将这些反馈提炼成一份不超过 200 字的中文《读者品味画像》（taste_profile.md），分两段输出：
1. **明确偏好的主题与风格**（例如喜欢的机制类型、研究视角、问题域）；
2. **明确排斥的内容**（例如不想看的方向、过于琐碎的写法）。
只基于真实反馈总结，不要过度猜测。

（输出格式：JSON，preferences 字段写第 1 段，dislikes 字段写第 2 段；两段合计不超过 200 字，各段只写内容本身，不要重复小标题。若某一方向没有足够证据，就写“暂无明确信号”。）

反馈记录（按时间从新到旧，每篇文章只保留最近一次投票）：
{records}
"""

TASTE_SCHEMA = {
    "type": "object",
    "properties": {"preferences": {"type": "string"}, "dislikes": {"type": "string"}},
    "required": ["preferences", "dislikes"],
    "additionalProperties": False,
}

# ============================================================================ Step 1: editor

EDITOR_SYSTEM = "你是一位兼具统计学、微观经济理论与 AI 前沿视野的专栏主编。"

EDITOR_INTRO = """下面有约 {n} 篇来自顶尖期刊、名校学者或顶级实验室的候选文章（含标题、作者/机构、来源、年份与摘要）。
请从中严格只选出 **1 篇** 最值得做成通勤阅读选题的文章。

本次主题：{topic_label}——候选来自{topic_sources}。

通用硬性标准：
- 坚决淘汰：纯工程调参、微小指标刷榜、高度技术性的渐近证明微调、缺乏普遍洞见的窄领域报告。
- 优先选择：核心思想反直觉、提出了一个优雅的新概念/新工具/新悖论、或者揭示了深刻的统计陷阱、激励博弈或系统权衡（trade-off）的文章。

学者博客与精选学者论文（CURATED_SCHOLARS）的筛选规则：
- 来自学者博客和精选学者池的候选文章依然必须经过严格筛选，淘汰纯底层工程/硬件实现（如芯片设计、推理算子优化）与细枝末节的定理微调；
- 优先挑选具有清晰统计/概率直觉、评测方法论、概率校准、人机协作、数据定价、博弈激励、安全对齐或宏观范式启发的文章；
- 若某篇博客已注明“已合并对应论文”，它代表同一研究的博客解读与原论文，按一篇看待。

其他底线：公司新闻、融资/估值公告、产品发布与营销稿、播客节目单、活动通知和新闻汇总一律不选；标注“付费墙：仅有导语”的候选，只有在导语本身已讲清核心论点时才考虑。
"""

EDITOR_MODE_EXPLOIT = "请紧密结合以下《读者品味画像》，优先挑选最契合读者兴趣、且避开其排斥方向的文章：{taste_profile_md}"
EDITOR_MODE_EXPLORE = ("本次为「随机探索模式」，请**刻意忽略**读者以往的阅读偏好，完全以“思想本身是否足够惊艳、反直觉或具有跨学科启发”为唯一标准，"
                       "帮读者拓宽视野。")

EDITOR_LLM_BALANCE = """llm 主题今天共选 {total} 篇（每篇单独挑选），请做轻度的来源与题材平衡：
- {total} 篇中至少 1 篇是顶级学者/实验室的学术研究（论文或学者、课题组博客），至少 1 篇是高质量的工业界工程/研究博客，至少 {venue_min} 篇来自顶会/顶刊论文（NeurIPS / ICML / ICLR / COLT / ALT / JMLR）；
- 顶会论文里，Oral（大会口头报告，录用论文中最靠前的一小批）的质量信号最强，其次是 Spotlight：同等条件下优先 Oral；
- 同一个细分话题最多 {max_per_sub} 篇。
今天已选：{picked}
{constraint}"""

EDITOR_OUTPUT = """候选列表：
{cards}

只输出 JSON：{{"selected_index": int, "reason": "一句话说明为什么它最惊艳"}}。
（本站扩展字段：reason_en 为同一句理由的英文版{subtopic_hint}。）"""


EDITOR_CLASSIC_SLOT = """本篇是今天的「经典回顾」名额：下面只保留了发表 {age} 年以上、被大量引用的经典论文。
请选一篇核心思想至今仍有生命力的：最好能讲清它当年要解决什么问题、提出了什么概念或工具、为什么今天还在用。
上面的通用标准照样适用：只有技术细节、缺乏普遍洞见的不选。"""


def editor_prompt(topic: str, cards: str, n: int, mode: str, taste_md: str, llm_picked: str | None,
                  llm_constraint: str, classic_slot: bool = False) -> str:
    label, sources = TOPIC_DESC[topic]
    parts = [EDITOR_INTRO.format(n=n, topic_label=label, topic_sources=sources)]
    if classic_slot:
        parts.append(EDITOR_CLASSIC_SLOT.format(age=config.CLASSIC_MIN_AGE))
    if topic == "llm":
        parts.append(EDITOR_LLM_BALANCE.format(total=config.DAILY_QUOTA["llm"], max_per_sub=config.LLM_MAX_PER_SUBTOPIC,
                                               venue_min=config.VENUE_MIN_PER_DAY, picked=llm_picked or "（尚无）",
                                               constraint=llm_constraint).rstrip())
    mode_text = EDITOR_MODE_EXPLOIT.format(taste_profile_md=taste_md.strip()) if mode == "exploit" else EDITOR_MODE_EXPLORE
    parts.append("当前筛选模式：\n" + mode_text)
    hint = ""
    if topic == "llm":
        hint = "；subtopic 为所选文章最贴近的细分话题，取值：" + "、".join(
            f"{k}={v}" for k, v in config.LLM_SUBTOPIC_LABELS.items())
    parts.append(EDITOR_OUTPUT.format(cards=cards, subtopic_hint=hint))
    return "\n\n".join(parts)


def editor_schema(indices: list[int], with_subtopic: bool) -> dict:
    props = {
        "selected_index": {"type": "integer", "enum": indices},
        "reason": {"type": "string"},
        "reason_en": {"type": "string"},
    }
    required = ["selected_index", "reason", "reason_en"]
    if with_subtopic:
        props["subtopic"] = {"type": "string", "enum": config.LLM_SUBTOPICS}
        required.append("subtopic")
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


# ============================================================================ research (thin sources)

RESEARCH_SYSTEM = "你是一位严谨的科研事实核查员。只记录能在可靠来源中直接核实的事实，不做推测。"

RESEARCH_PROMPT = """我们要为下面这篇{kind_zh}写一篇科普文章，但手头的原文篇幅很短，信息不足。
请联网检索并核对这篇作品本身的可靠信息：优先作者主页/论文 PDF/出版社页面/arXiv/会议页面/作者本人的博客或讲稿，其次是权威二手来源。

需要核实的要点：研究问题与设定、核心方法或模型、关键结论与（原文给出的）具体数字、重要背景（发表年份、作者机构）。
输出要求：
- 中文要点列表，每条后面用括号注明来源网址；
- 只写在来源中直接读到的内容；查不到就写“未查到”，不要猜；
- 不要写任何与这篇作品无关的内容；总长度控制在 1500 字以内。

作品元数据：
{meta}

已有摘要/导语：
{abstract}
"""

# ============================================================================ Step 2: writer

WRITER_SYSTEM = "你是一位严谨、克制的中英双语科学作者，为一个通勤阅读站撰写研究解读。"

WRITER_SPEC = """请根据提供的真实论文/文章原文与元数据，同时撰写两个深度的**中英双语**版本，严格遵守以下写作纪律：

### 版本 A：非常科普版（`accessible`）
- **目标读者**：零专业背景也能一口气读懂（参考篇幅：中文约 1200–1800 字，英文约 800–1200 词）。
- **讲故事手法**：**鼓励用日常生活中的具体场景来“讲一个完整的小故事”**，通过故事里人物遇到的两难处境、误判或反转，自然引出这篇研究的核心直觉（像 *Freakonomics* 或优秀非虚构专栏的叙事感）；避免生硬、说教式的廉价类比。
- **零术语门槛**：尽量不出现公式和专业术语；若必须提及某个概念，直接顺手用大白话讲清它的意思。
- **结构**：用流畅的叙事小节展开（问题故事 → 背后的巧妙机制 → 原文里最反直觉的一个真实发现 → 对现实或 AI 的启发）。

### 版本 B：稍微专业一点的进阶版（`detailed`）
- **目标读者**：想多了解一些研究细节，**懂基础概率论**（期望、方差、条件概率、贝叶斯更新、独立性等），但**不希望陷入繁琐的数学推导或底层代码**（参考篇幅：中文约 2000–3200 字，英文约 1300–2100 词）。
- **写作重点**：
  - 剥离故事外壳，直击核心机制：讲清楚原文的**模型/问题设定、核心变量、关键假设、实验设计或实证方法**。
  - **点到为止的数学**：只保留 1–2 个最能一针见血揭示机制的核心公式（用标准 LaTeX `$...$` 或 `$$...$$`），逐项解释每个符号的直觉含义，**不写冗长证明、不堆砌复杂记号**。
  - **专业术语即时解释**：涉及领域专有名词时，简明给出准确定义。
  - **审稿人视角**：专门留出一节，严谨指出这篇研究隐含的最强假设、可能失效的边界条件，以及与当下 AI 或经济问题的深层联系。
- **固定结构**：
  - 中文：`## 一、研究设定与核心痛点` / `## 二、核心机制与关键细节` / `## 三、实证结果或关键案例` / `## 四、核心假设、边界与延伸`
  - 英文：`## 1. Setup and Core Question` / `## 2. Mechanism and Key Details` / `## 3. Empirical Evidence or Key Case` / `## 4. Assumptions, Limits, and Implications`

### 通用底线
- 严格忠于提供的原文与摘要，绝不编造未提及的实验数字、历史细节或链接；严禁营销腔（“震惊”“颠覆”等）。
- 英文版独立成文，不要逐字机翻，风格对标 *Quanta Magazine* 与 *Anthropic Research* 的高质量科学随笔。

请严格按以下 JSON 格式输出（不要包裹在多余说明文字中）：
{
  "topic": "stat | econ | llm",
  "tags_zh": ["标签1", "标签2"],
  "tags_en": ["Tag1", "Tag2"],
  "zh": {
    "title": "克制而有吸引力的中文标题",
    "summary": "两句话中文导语，用于首页列表预览",
    "accessible_md": "中文非常科普版（故事叙事风格）Markdown 正文",
    "detailed_md": "中文进阶版（清晰机制与细节、轻数学）Markdown 正文"
  },
  "en": {
    "title": "Concise, Editorial English Title",
    "summary": "Two-sentence English lead for the index list",
    "accessible_md": "English accessible version (story-driven) Markdown body",
    "detailed_md": "English detailed version (clear mechanism & methodology, light math) Markdown body"
  }
}"""

WRITER_SITE_RULES = """### 本站排版与核实补充规则（与上文同样必须遵守）
- topic 必须是 "{topic}"；tags 各 2–3 个。
- Markdown：不要 H1，不要把文章标题再写成小标题；小节标题用 "## "（小节内可用 "### "）。允许段落、**粗体**、*斜体*、> 引用、- 或 1. 列表、`行内代码`。禁止链接、网址、原始 HTML、图片、表格。
- 进阶版的四个小节标题必须与上面的固定结构**逐字一致**、顺序一致，且只用这四个 "## " 标题。
- 公式只出现在进阶版：行内 $...$，独立公式 $$...$$ 并单独成行；LaTeX 只用 KaTeX 支持的标准命令。科普版不写公式。
- 金额不要用裸露的 $ 符号：写“美元 / USD”，或转义成 \\$。
- 故事里的人物、场景可以虚构，但必须让读者清楚这是设想的情境；凡是“研究发现/原文数据/历史事实”，只能来自下面的原始材料（含联网核实笔记），数字照原文写，不要换算或四舍五入出原文没有的数。
- 原始材料里的正文是完整的（论文：从开头一直到参考文献之前，参考文献和附录已去掉，不需要读）。动笔之前必须从头到尾读完正文，不能只看开头几页；文章里的设定、机制、结果和局限要来自正文各处，而不只是摘要和引言。
- 篇幅：上面的字数只是参考，没有上限，不必凑字数也不必压缩；以把内容讲清楚为准。

### 通读要求：先读完，再动笔
输出 JSON 的第一个字段 reading_notes 要在写文章之前完成，它证明你读完了正文：
- sections：按正文顺序，从第一节一直记到最后一节（引言、每个主体小节、实验/证明/讨论、结论都要有）。每条写 section（这一节的标题或编号）、quote（从这一节里**逐字复制**的一句原文，8–20 个英文单词；选纯文字的句子，避开公式、表格和图注）、notes（这一节讲了什么，1–3 句中文）。长的小节每隔两三页再加一条。全文至少 {min_notes} 条，最后一条必须来自正文的结尾部分（结论或最后一节）。
- 系统会把每条 quote 与正文逐字比对，并检查引文是否覆盖了正文从头到尾的每一部分：引文在正文里找不到，或者有大段正文没有任何引文，这一稿都会被退回重读。
- prior_work：根据正文（主要是引言和相关工作部分），用 2–4 句话概括这项工作之前的文献做了什么、还缺什么。只提正文里讨论过的工作；作者和年份以正文和参考文献列表为准，不要凭记忆补充。
- contribution：用 1–3 句话说明它相对已有文献的贡献（新问题、新方法、新结论或新证据）。
- 原文是博客或评论文章时，这两项写它与所讨论的已有工作的关系；确实没有，就写“不适用”。
{literature_rules}{review_rules}
### 主编的选题理由（{mode_label}）
{reason}

### 原始材料（唯一事实来源）
元数据：
{meta}

{source_text}
"""

WRITER_LITERATURE_PAPER = """
### 文献与贡献（写进文章）
- 进阶版第一节（“## 一、研究设定与核心痛点” / “## 1. Setup and Core Question”）里加一个小标题“### 已有文献与本文贡献”（英文版为“### Prior Work and Contribution”），用 2–4 句话讲清已有文献做了什么、这篇论文补上了什么。内容来自 reading_notes 的 prior_work 和 contribution，同样不编造。
- 科普版用 1–2 句大白话带过（例如“以前的研究大多……，这篇论文第一次……”），不要列文献名单。
"""

WRITER_REVIEWS = """
### 审稿记录（写进文章）
- 原始材料的最后附有这篇论文在 OpenReview 上的「公开审稿记录」。进阶版第四节（“## 四、核心假设、边界与延伸” / “## 4. Assumptions, Limits, and Implications”）的末尾加一个小标题“### 审稿人怎么看（OpenReview）”（英文版为“### What the Reviewers Said (OpenReview)”），用一到两段（约 4–8 句）概括：
  - 审稿人主要肯定了什么、主要质疑了什么；记录里有打分，就照记录写出每位审稿人的分数；
  - 作者怎么回应：补了哪些实验、改了哪些地方，哪些质疑没有正面回答；
  - 结果：录用（以及 Oral / Spotlight / Poster）、拒稿、撤稿，还是仍在审稿中，以记录里的“会议与状态”和录用决定为准。
- 只依据「公开审稿记录」，不推测记录里没有的内容（没有取到的审稿意见、最终分数、审稿人身份）。审稿意见本身没有公开、只能从作者回复里的引文看到时，要明说这些意见来自作者回复里的引述。分清哪些是审稿人的话、哪些是作者的话。
- 审稿人只用匿名编号（如 Reviewer iqtP）或“一位审稿人”称呼，不猜他们是谁，也不用“他”“她”指代（英文不用 he / she，用 the reviewer 或 they）。不写链接：网站会在文章旁边给出 OpenReview 的链接。
- 科普版可以用一两句话提一下审稿人最主要的质疑和作者的回应，也可以不提。
"""

REVIEW_SECTION = """网站上已经有一篇写好的文章，讲的是下面这篇 AI 论文。论文在 OpenReview 上的公开审稿记录附在最后。请为这篇文章补写一个小节，放在进阶版第四节（“## 四、核心假设、边界与延伸” / “## 4. Assumptions, Limits, and Implications”）的末尾。

只写这一个小节，中英文各一份：
- 中文以一行“### 审稿人怎么看（OpenReview）”开头，英文以一行“### What the Reviewers Said (OpenReview)”开头，标题下面各写一到两段（约 4–8 句），不加别的小标题。
  - 审稿人主要肯定了什么、主要质疑了什么；记录里有打分，就照记录写出每位审稿人的分数；
  - 作者怎么回应：补了哪些实验、改了哪些地方，哪些质疑没有正面回答；
  - 结果：录用（以及 Oral / Spotlight / Poster）、拒稿、撤稿，还是仍在审稿中，以记录里的“会议与状态”和录用决定为准。
- 只依据「公开审稿记录」，不推测记录里没有的内容（没有取到的审稿意见、最终分数、审稿人身份）。审稿意见本身没有公开、只能从作者回复里的引文看到时，要明说这些意见来自作者回复里的引述。分清哪些是审稿人的话、哪些是作者的话。
- 审稿人只用匿名编号（如 Reviewer iqtP）或“一位审稿人”称呼，不猜他们是谁，也不用“他”“她”指代（英文不用 he / she，用 the reviewer 或 they）。不写链接：网站会在文章旁边给出 OpenReview 的链接。不写公式。
- 和文章接得上：术语用文章里的叫法；文章前面讲过的内容不要重复展开，只在需要时点一句。
- 文风和文章一致：克制、具体，不用营销腔。数字只能来自审稿记录或文章本身。

只输出 JSON：{{"review_zh": "### 审稿人怎么看（OpenReview）\\n……", "review_en": "### What the Reviewers Said (OpenReview)\\n……"}}

【论文】{title}

【文章进阶版（中文）】
{zh_detailed}

【文章进阶版（英文）】
{en_detailed}

【公开审稿记录】
{reviews}
"""


def review_section_schema() -> dict:
    return {"type": "object",
            "properties": {"review_zh": {"type": "string"}, "review_en": {"type": "string"}},
            "required": ["review_zh", "review_en"], "additionalProperties": False}


WRITER_REVISE = """上一版 JSON 存在以下问题。请在保持其余内容基本不变的前提下逐条修正，然后输出修正后的**完整** JSON（同一格式）：
{problems}"""


def writer_schema() -> dict:
    lang = {
        "type": "object",
        "properties": {"title": {"type": "string"}, "summary": {"type": "string"},
                       "accessible_md": {"type": "string"}, "detailed_md": {"type": "string"}},
        "required": ["title", "summary", "accessible_md", "detailed_md"],
        "additionalProperties": False,
    }
    notes = {
        "type": "object",
        "properties": {
            "sections": {"type": "array", "items": {
                "type": "object",
                "properties": {"section": {"type": "string"}, "quote": {"type": "string"}, "notes": {"type": "string"}},
                "required": ["section", "quote", "notes"],
                "additionalProperties": False,
            }},
            "prior_work": {"type": "string"},
            "contribution": {"type": "string"},
        },
        "required": ["sections", "prior_work", "contribution"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "reading_notes": notes,
            "topic": {"type": "string", "enum": list(config.TOPICS)},
            "tags_zh": {"type": "array", "items": {"type": "string"}},
            "tags_en": {"type": "array", "items": {"type": "string"}},
            "zh": lang,
            "en": lang,
        },
        "required": ["reading_notes", "topic", "tags_zh", "tags_en", "zh", "en"],
        "additionalProperties": False,
    }
