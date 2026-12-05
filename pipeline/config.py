"""Pipeline configuration: quotas, exploration rate, and every verified source ID.

All IDs below were checked against the live OpenAlex / Crossref / arXiv APIs and the feeds were
fetched once (December 2026). If a journal moves its feed or a homepage is redesigned, the
pipeline logs a warning for that one source and carries on with the rest (graceful degradation);
`python scripts/check_sources.py` re-tests everything in one go.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

# --------------------------------------------------------------------------- daily plan

DAILY_QUOTA = {"stat": 2, "econ": 2, "llm": 2}          # 6 articles per day (the reader asked for 2 per topic)
EXPLOIT_PROB = 0.6                                       # 60/40 epsilon-greedy: P(exploit)=0.6, P(explore)=0.4
POOL_SIZE = {"stat": 24, "econ": 24, "llm": 34}           # "24 选 2" / "24 选 2" / "34 选 2"
POOL_MIN = {"stat": 6, "econ": 6, "llm": 10}               # below this the topic still runs, with a warning
EXTRA_MAX = 3                                            # 「再来一篇」: at most this many per run
ADD_MAX = 4                                              # papers the reader names (run_daily --add) per run

# Classics. The OpenAlex random sample of the top journals is drawn per era and from influential papers only
# (a plain "cited > 20 since 1950" sample was mostly obscure, narrow papers the editor rightly passed over), and
# each day's picks include at least CLASSIC_MIN_PER_DAY classics, enforced in code like the llm balance.
CLASSIC_MIN_AGE = 10                                     # years: a classic was published at least this long ago
CLASSIC_MIN_CITES = {"stat": 300, "econ": 300}           # OpenAlex citation floor for the classic sample
CLASSIC_ERAS = [("1950-01-01", "1979-12-31"),            # an equal share of the sample from each era;
                ("1980-01-01", "1999-12-31"),            # None = up to the CLASSIC_MIN_AGE cutoff
                ("2000-01-01", None)]
CLASSIC_MIN_PER_DAY = {"stat": 1, "econ": 1, "llm": 0}   # half the topic's picks; llm stays frontier research by design
OPENALEX_SAMPLE = 21                                     # sample=7 per era &seed=<today's random number>; some
                                                         # open copies turn out not to download (fulltext_ready)
TOPICS = ("stat", "econ", "llm")

# Per-pool composition caps (bucket -> max items). Leftover room is filled from any bucket.
POOL_MIX = {
    "stat": {"classic": 9, "latest": 6, "scholar_blog": 3, "scholar_paper": 3},
    "econ": {"classic": 8, "latest": 5, "working_paper": 3, "business_blog": 4, "scholar_paper": 2},
    "llm": {"paper": 8, "venue_paper": 8, "scholar_paper": 4, "industry_blog": 9, "scholar_blog": 5},
}
# Top ML / learning-theory venues (pipeline/sources/venues.py): NeurIPS / ICML / ICLR papers drawn from the
# conferences' own lists with Oral > Spotlight > Poster weights, plus highly cited NeurIPS / ICML / ICLR (before
# 2020), COLT / ALT and JMLR papers. At least VENUE_MIN_PER_DAY of the day's llm picks come from them.
VENUE_MIN_PER_DAY = 1
MAX_PER_SOURCE = {"default": 2, "industry_blog": 1, "business_blog": 1,   # per feed/blog
                  "scholar": 2,                                          # per curated scholar
                  "api": 3}                                              # per journal / API query

# llm balance (user requirement): >=1 academic (top scholar / lab paper or scholar blog) and
# >=1 industry engineering/research blog among the day's llm picks; at most LLM_MAX_PER_SUBTOPIC
# picks on one sub-topic.
LLM_BALANCE = {"academic": 1, "industry": 1}
LLM_MAX_PER_SUBTOPIC = 1              # with 2 llm picks a day: two different sub-topics
LLM_SUBTOPICS = [
    "benchmark_eval",        # Benchmark 设计与统计评测
    "interpretability",      # Mechanistic Interpretability
    "alignment",             # 对齐 / 安全
    "test_time_compute",     # Test-Time Compute 与 Overthinking
    "model_collapse",        # 模型坍塌与合成数据
    "human_ai",              # 人机协作悖论
    "calibration",           # 概率校准与认识论
    "ai_game_theory",        # AI 博弈与算法合谋
    "learning_theory",       # 学习理论（泛化、样本复杂度、在线学习）
    "optimization",          # 优化与训练动力学
    "generative_models",     # 生成模型（扩散、自回归、表示学习）
    "reinforcement_learning",  # 强化学习与决策
    "other",
]
LLM_SUBTOPIC_LABELS = {
    "benchmark_eval": "Benchmark 设计与统计评测",
    "interpretability": "可解释性（Mechanistic Interpretability）",
    "alignment": "对齐（Alignment）与安全",
    "test_time_compute": "Test-Time Compute 与 Overthinking",
    "model_collapse": "模型坍塌与合成数据",
    "human_ai": "人机协作悖论",
    "calibration": "概率校准与认识论",
    "ai_game_theory": "AI 博弈与算法合谋",
    "learning_theory": "学习理论（泛化、样本复杂度、在线学习）",
    "optimization": "优化与训练动力学",
    "generative_models": "生成模型（扩散、自回归、表示学习）",
    "reinforcement_learning": "强化学习与决策",
    "other": "其他",
}

# --------------------------------------------------------------------------- LLM

def _env(name: str, default: str = "") -> str:
    """Environment knob; an empty value (an unset Actions variable expands to "") means the default."""
    return os.environ.get(name, "").strip() or default


# Model: BS_MODEL pins a model (an exact ID, or a CLI alias such as "opus"). Left empty, the Claude Code
# backend passes the BS_MODEL_FAMILY alias (its newest model) and the API backend asks the Models API for
# the newest model of that line that supports structured outputs + effort.
MODEL = _env("BS_MODEL")
MODEL_FAMILY = _env("BS_MODEL_FAMILY", "opus")
EFFORT = {
    "taste": _env("BS_EFFORT_TASTE", "low"),
    "editor": _env("BS_EFFORT_EDITOR", "medium"),
    "research": _env("BS_EFFORT_RESEARCH", "medium"),
    "writer": _env("BS_EFFORT_WRITER", "high"),
    "reviews": _env("BS_EFFORT_WRITER", "high"),       # the reviewers subsection added to an article on the site
}
MAX_TOKENS = {"taste": 4000, "editor": 8000, "research": 16000, "writer": 64000, "reviews": 8000}
USE_SERVER_FALLBACK = _env("BS_FALLBACKS", "1") != "0"   # fallbacks="default" (beta): survive overloads
ENABLE_WEB_RESEARCH = _env("BS_WEB_RESEARCH", "1") != "0"
RESEARCH_BELOW_CHARS = 6000          # posts shorter than this get the web-verification step
MIN_SOURCE_CHARS = 700               # never write from less than this much real text (title+abstract+notes)
# Full text (the reader's rule): an article is written only from the complete source. A paper's main text is
# read from start to finish (references and appendix are left out); a paper without one is skipped.
PAPER_MIN_MAIN_CHARS = 8000          # a shorter "main text" is an abstract page or a broken extraction
POST_MIN_CHARS = 3000                # a shorter post is a link, a teaser or a paper's landing page (an abstract)
TEASER_MIN_CHARS = 3000              # a paywalled post counts only if its public page has this much
FULLTEXT_MAX_CHARS = 220000          # a longer main text cannot be read in one pass: the paper is skipped
REFERENCES_MAX_CHARS = 120000        # the reference list next to it (to check names and years, not to read): the
                                     # whole list; only a runaway one (an appendix taken for it) is cut
RELATED_MAX_CHARS = 40000            # a post's own paper, as supplementary material
PDF_MAX_PAGES = 300                  # more than this is a book or a thesis, not one paper
PDF_MAX_BYTES = 40 * 1024 * 1024
PROBE_SECONDS = 120                  # all checks that pool candidates' PDFs really download, together
PROBE_WORKERS = 8
MAX_CANDIDATE_ATTEMPTS = 4           # per slot: if a pick fails (no full text, quality gate), re-ask the editor

# Time limits. A slow or overloaded API, or a used-up plan, must end a run quickly instead of holding it (and
# the 「再来一篇」 spinner) for an hour: every LLM call has a cap, and the whole run has a budget. Typical times:
# editor ~10 s, research ~1.5 min, writer ~2-5 min, so the caps leave ample room for a slow day.
LLM_CALL_TIMEOUT = {"taste": 300, "editor": 360, "research": 600, "writer": 900, "reviews": 600}   # seconds per call
RUN_BUDGET_MIN = {"daily": 105, "extra": 28, "add": 50, "reviews": 40}   # minutes; the workflow step's own timeout is a
                                                                          # little longer
MIN_SECONDS_FOR_ARTICLE = 300        # don't start on another candidate with less time than this left
CLI_MAX_RETRIES = 3                  # Claude Code's own API retries per call (its default of 10 can take 30 min)

DETAILED_HEADINGS = {
    "zh": ["## 一、研究设定与核心痛点", "## 二、核心机制与关键细节", "## 三、实证结果或关键案例", "## 四、核心假设、边界与延伸"],
    "en": ["## 1. Setup and Core Question", "## 2. Mechanism and Key Details", "## 3. Empirical Evidence or Key Case",
           "## 4. Assumptions, Limits, and Implications"],
}
# Papers: a short subsection of the detailed version on what the earlier literature did and what this paper adds
# (the reader asked for it), inside section 1.
LITERATURE_HEADINGS = {"zh": "### 已有文献与本文贡献", "en": "### Prior Work and Contribution"}
# AI papers already on the site (pipeline/backfill.py): their OpenReview record is looked up again every
# REVIEW_RECHECK_DAYS until the venue has decided (accepted, or a decision), for at most REVIEW_GIVE_UP_DAYS after the
# article; at most REVIEW_WRITES_PER_RUN reviewers subsections are written per run (one Claude call each).
REVIEW_RECHECK_DAYS = 7
REVIEW_GIVE_UP_DAYS = 180
REVIEW_WRITES_PER_RUN = 6
# AI papers with a public review on OpenReview: what the reviewers said and how the authors answered (section 4).
REVIEW_HEADINGS = {"zh": "### 审稿人怎么看（OpenReview）", "en": "### What the Reviewers Said (OpenReview)"}
READ_END_FRACTION = 0.85             # the writer's last verbatim quote must come from the final 15% of the text
BANNED_PHRASES = [
    "震惊", "颠覆", "重磅", "炸裂", "史诗级", "革命性", "神级", "必读", "封神", "吊打", "王炸", "逆天", "惊天",
    "shocking", "game-changer", "game changer", "revolutionary", "mind-blowing", "mind blowing", "jaw-dropping",
    "groundbreaking", "earth-shattering", "you won't believe", "must-read",
]

# --------------------------------------------------------------------------- HTTP

CONTACT_EMAIL = _env("CONTACT_EMAIL")                               # optional: OpenAlex/Crossref polite pool
OPENALEX_API_KEY = _env("OPENALEX_API_KEY")                         # recommended (free key, metered API)
USER_AGENT_FEEDS = "Mozilla/5.0 (compatible; BetweenStationsReader/1.0; personal RSS reader)"
USER_AGENT_API = "BetweenStations/1.0 (personal reading pipeline" + (f"; mailto:{CONTACT_EMAIL}" if CONTACT_EMAIL else "") + ")"
HTTP_TIMEOUT = 30                    # per connect/read; HTTP_MAX_SECONDS caps a whole download
HTTP_MAX_SECONDS = 120
HTTP_MAX_RETRY_AFTER = 30            # 429: wait a Retry-After up to this; a longer one skips that host for the run
PDF_MAX_SECONDS = 60                 # text extraction from one PDF
HOST_MIN_INTERVAL = {"export.arxiv.org": 3.2, "arxiv.org": 1.0, "api.openalex.org": 0.12, "api.crossref.org": 0.25,
                     # OpenReview's search allows 20 requests a minute (API 2) and 5 a minute (API 1, venues before 2024)
                     "api2.openreview.net": 3.2, "api.openreview.net": 12.5}

# --------------------------------------------------------------------------- journals


@dataclass(frozen=True)
class Journal:
    key: str
    name: str
    short: str
    topic: str
    openalex_ids: tuple[str, ...]
    issns: tuple[str, ...]                    # Crossref: tried in order (print, electronic)
    rss: tuple[str, ...] = ()
    note: str = ""


STAT_JOURNALS = [
    Journal("aos", "The Annals of Statistics", "AoS", "stat", ("S119757635",), ("0090-5364", "2168-8966"),
            note="Project Euclid has no usable RSS; latest via Crossref."),
    Journal("ams", "The Annals of Mathematical Statistics", "Ann. Math. Stat.", "stat", ("S5762857",),
            ("0003-4851", "2168-8990"), note="Predecessor of AoS (1930-1972); classic sampling only."),
    Journal("jasa", "Journal of the American Statistical Association", "JASA", "stat", ("S4394736638",),
            ("0162-1459", "1537-274X"), rss=("https://www.tandfonline.com/feed/rss/uasa20",)),
    Journal("biometrika", "Biometrika", "Biometrika", "stat", ("S172180718",), ("0006-3444", "1464-3510"),
            note="OUP site blocks automated clients; latest via Crossref."),
    Journal("jrssb", "Journal of the Royal Statistical Society Series B: Statistical Methodology", "JRSS-B", "stat",
            ("S145009937", "S2764851895"), ("1369-7412", "1467-9868"),
            note="S2764851895 = Series B (Methodological), 1934-1998."),
]

ECON_JOURNALS = [
    Journal("aer", "American Economic Review", "AER", "econ", ("S23254222",), ("0002-8282", "1944-7981"),
            rss=("https://pubs.aeaweb.org/action/showFeed?type=etoc&feed=rss&jc=aer",)),
    Journal("ecta", "Econometrica", "Econometrica", "econ", ("S95464858",), ("0012-9682", "1468-0262"),
            rss=("https://onlinelibrary.wiley.com/feed/14680262/most-recent",)),
    Journal("jpe", "Journal of Political Economy", "JPE", "econ", ("S95323914",), ("0022-3808", "1537-534X"),
            rss=("https://www.journals.uchicago.edu/action/showFeed?type=axatoc&feed=rss&jc=jpe",
                 "https://www.journals.uchicago.edu/action/showFeed?type=etoc&feed=rss&jc=jpe")),
    Journal("qje", "The Quarterly Journal of Economics", "QJE", "econ", ("S203860005",), ("0033-5533", "1531-4650"),
            rss=("https://academic.oup.com/rss/site_5504/advanceAccess_3365.xml",
                 "https://academic.oup.com/rss/site_5504/3365.xml")),
    Journal("restud", "The Review of Economic Studies", "REStud", "econ", ("S88935262",), ("0034-6527", "1467-937X"),
            note="OUP site blocks automated clients; latest via Crossref."),
]

NBER = {"openalex_id": "S2809516038", "rss": "https://www.nber.org/rss/new.xml", "name": "NBER Working Paper",
        "short": "NBER", "doi_prefix": "10.3386/w"}

# Non-research items that journals and feeds carry
JUNK_TITLE = (r"^(front|back)\s*matter|^backmatter|^frontmatter|^index\b|^volume information|^issue information|"
              r"^erratum|^errata|^corrigend|^correction|^retraction|^comment(s)? on\b|^reply\b|^rejoinder|^discussion of\b|"
              r"^report of the|^minutes of|^editorial\b|^editor'?s note|^announcement|^in memoriam|^obituary|"
              r"^call for papers|^book review|^recent (books|publications)|^list of referees|^acknowledg|^contents\b|"
              r"^masthead|^\[?no title")

# --------------------------------------------------------------------------- venues & institutions (llm/econ gates)

ARXIV_SOURCE = "S4306400194"
LLM_VENUES = {
    "S4363606243": "NeurIPS", "S4306419644": "ICML", "S4306419637": "ICLR", "S4363608973": "ACM EC",
    "S137773608": "Nature", "S3880285": "Science", "S4363608721": "PMLR",
}
# OpenAlex subfields used for gating
SUBFIELD_AI = "1702"
SUBFIELD_COMP_THEORY = "1703"
SUBFIELD_ECON = "2002"
SUBFIELD_STATS = "2613"
SUBFIELD_DECISION_STATS = "1804"
LLM_SUBFIELDS = (SUBFIELD_AI, SUBFIELD_COMP_THEORY, "1706", "1707", "1709", "1710", "1711")  # CS subfields

ELITE_SCHOOLS = {
    "I63966007": "MIT", "I136199984": "Harvard", "I97018004": "Stanford", "I20089843": "Princeton",
    "I40347166": "UChicago", "I57206974": "NYU", "I78577930": "Columbia", "I95457486": "UC Berkeley",
    "I32971472": "Yale", "I111979921": "Northwestern", "I79576946": "Penn", "I40120149": "Oxford",
    "I241749": "Cambridge", "I909854389": "LSE", "I122411786": "Caltech", "I74973139": "CMU",
    "I161318765": "UCLA", "I201448701": "University of Washington", "I185261750": "University of Toronto",
    "I35440088": "ETH Zurich", "I45129253": "UCL", "I170897317": "Duke", "I205783295": "Cornell",
    "I27837315": "Michigan", "I27804330": "Brown", "I107672454": "Dartmouth", "I4210164802": "Mila",
    "I99065089": "Tsinghua", "I20231570": "Peking University", "I5124864": "EPFL", "I98677209": "Edinburgh",
    "I47508984": "Imperial College London", "I889458895": "University of Hong Kong",
}
TOP_LABS = {
    "I4210161460": "OpenAI", "I4387930290": "Anthropic", "I4210090411": "Google DeepMind",
    "I1291425158": "Google", "I4210114444": "Meta", "I1290206253": "Microsoft",
    "I4210113369": "Microsoft Research", "I4210164937": "Microsoft Research", "I4210124949": "Microsoft Research",
    "I4400600948": "Microsoft Research", "I4401726785": "Microsoft Research", "I4402554038": "Microsoft Research",
}
ECON_ELITE = {k: v for k, v in ELITE_SCHOOLS.items()
              if v in {"MIT", "Harvard", "Stanford", "Princeton", "UChicago", "NYU", "Columbia", "UC Berkeley", "Yale",
                       "Northwestern", "Penn", "Oxford", "Cambridge", "LSE", "Caltech", "CMU", "UCLA", "Duke",
                       "Cornell", "Michigan", "Brown", "Dartmouth", "UCL", "Imperial College London", "ETH Zurich"}}

# OpenAlex keyword queries for the llm focus areas (title_and_abstract.search, boolean syntax)
LLM_FOCUS_QUERIES = {
    "benchmark_eval": '"benchmark" AND ("language model" OR LLM) AND (evaluation OR contamination OR "statistical")',
    "interpretability": '"mechanistic interpretability" OR "sparse autoencoder" OR "circuit discovery" OR superposition',
    "alignment": '(alignment OR "reward hacking" OR sycophancy OR "deceptive" OR "scalable oversight") AND ("language model" OR LLM)',
    "test_time_compute": '"test-time compute" OR "inference-time scaling" OR overthinking OR ("chain-of-thought" AND reasoning)',
    "model_collapse": '("model collapse" OR "synthetic data") AND ("language model" OR "generative model")',
    "human_ai": '("human-AI" OR "human–AI" OR "AI assistance" OR "AI advice") AND (collaboration OR complementarity OR "decision making")',
    "calibration": '(calibration OR "uncertainty quantification" OR "conformal prediction" OR "epistemic") AND ("language model" OR LLM)',
    "ai_game_theory": '"algorithmic collusion" OR ("game theory" AND ("language model" OR LLM)) OR ("multi-agent" AND (incentive OR "mechanism design"))',
}

# arXiv listing queries (freshest papers; gated afterwards by scholars / venue comments / OpenAlex institutions)
ARXIV_LLM_QUERY = (
    "(cat:cs.CL OR cat:cs.LG OR cat:cs.AI OR cat:cs.GT) AND ("
    'abs:"mechanistic interpretability" OR abs:"sparse autoencoder" OR abs:"test-time compute" OR abs:overthinking OR '
    'abs:"model collapse" OR abs:"synthetic data" OR abs:"reward hacking" OR abs:sycophancy OR abs:"scalable oversight" OR '
    'abs:calibration OR abs:"benchmark contamination" OR abs:"algorithmic collusion" OR abs:"human-AI" OR '
    'abs:"evaluation methodology" OR abs:"alignment faking")'
)
ARXIV_ECON_QUERY = "cat:econ.TH"
TOP_VENUE_COMMENT = (r"\b(NeurIPS|ICML|ICLR|COLM|ACM EC|EC ?'?\d{2}|Economics and Computation|Nature|Science|COLT|AISTATS|"
                     r"ACL|EMNLP|NAACL|FAccT)\b.*\b(20\d\d|accepted|camera|spotlight|oral)|"
                     r"\b(accepted|to appear|published)\b.*\b(NeurIPS|ICML|ICLR|COLM|ACM EC|Nature|Science|COLT)\b")

# --------------------------------------------------------------------------- feeds and blogs


@dataclass(frozen=True)
class Source:
    key: str
    name: str                                 # venue name shown in the reader
    short: str                                # venue_short
    kind: str                                 # "rss" | "sitemap" | "html"
    url: str
    bucket: str                               # pool bucket: industry_blog | scholar_blog | business_blog
    topics: tuple[str, ...]                   # allowed pools, first = default route
    link_pattern: str = ""                    # sitemap/html: regex an article URL must match
    exclude: str = ""                         # regex on title or URL to skip (news roundups, events...)
    include: str = ""                         # regex that title/categories must match (rss), optional
    max_age_days: int | None = 400            # None = keep classic posts eligible
    per_day: int = 3                          # newest unseen items considered per run
    teaser_only: bool = False                 # feed carries only a teaser (paywall) -> needs fetched text
    authors: tuple[str, ...] = ()             # default author(s) for single-author blogs
    affiliation: str = ""
    scholar: str = ""                         # matching CURATED_SCHOLARS name, if any
    url_fix: tuple[tuple[str, str], ...] = () # regex substitutions that repair broken feed links


BUSINESS_BLOGS = [
    Source("moneystuff", "Money Stuff (Bloomberg Opinion)", "Money Stuff", "rss",
           "https://www.bloomberg.com/opinion/authors/ARbTQlRLRjE/matthew-s-levine.rss", "business_blog", ("econ",),
           teaser_only=True, authors=("Matt Levine",), affiliation="Bloomberg Opinion"),
    Source("stratechery", "Stratechery", "Stratechery", "rss", "https://stratechery.com/feed/", "business_blog",
           ("econ",), exclude=r"^An Interview With|Podcast|^Sharp Tech|^Dithering", authors=("Ben Thompson",)),
    Source("constructionphysics", "Construction Physics", "Construction Physics", "rss",
           "https://www.construction-physics.com/feed", "business_blog", ("econ",), exclude=r"^Reading List",
           authors=("Brian Potter",)),
    Source("thediff", "The Diff", "The Diff", "rss", "https://www.thediff.co/archive/rss/", "business_blog",
           ("econ",), teaser_only=True, exclude=r"^Longreads|Open Thread", authors=("Byrne Hobart",)),
    Source("oneusefulthing", "One Useful Thing", "One Useful Thing", "rss", "https://www.oneusefulthing.org/feed",
           "business_blog", ("econ", "llm"), authors=("Ethan Mollick",), affiliation="Wharton, University of Pennsylvania"),
    Source("importai", "Import AI", "Import AI", "rss", "https://importai.substack.com/feed", "business_blog",
           ("econ", "llm"), authors=("Jack Clark",)),
]

INDUSTRY_BLOGS = [
    Source("anthropic", "Anthropic Research & Engineering", "Anthropic", "sitemap", "https://www.anthropic.com/sitemap.xml",
           "industry_blog", ("llm",), link_pattern=r"^https://www\.anthropic\.com/(research|engineering)/[a-z0-9][a-z0-9-]+/?$",
           exclude=r"/research/team/|/engineering/?$", affiliation="Anthropic"),
    Source("openai", "OpenAI Research", "OpenAI", "rss", "https://openai.com/news/rss.xml", "industry_blog", ("llm",),
           include=r"Research|Safety|Alignment|Engineering|Publication|Science", affiliation="OpenAI"),
    Source("deepmind", "Google DeepMind Blog", "Google DeepMind", "rss", "https://deepmind.google/blog/rss.xml",
           "industry_blog", ("llm",), affiliation="Google DeepMind"),
    Source("huggingface", "Hugging Face Blog", "Hugging Face", "rss", "https://huggingface.co/blog/feed.xml",
           "industry_blog", ("llm",), exclude=r"^Welcome |now available|^Introducing .* on Hugging Face|partner|Hub",
           affiliation="Hugging Face"),
    Source("chroma", "Chroma Research", "Chroma", "html", "https://www.trychroma.com/research", "industry_blog",
           ("llm",), link_pattern=r"^https://www\.trychroma\.com/research/[a-z0-9][a-z0-9-]+/?$", affiliation="Chroma"),
    Source("cursor", "Cursor Blog", "Cursor", "html", "https://cursor.com/blog", "industry_blog", ("llm",),
           link_pattern=r"^https://cursor\.com/blog/[a-z0-9][a-z0-9-]+/?$", exclude=r"/blog/(topic|page|category)/",
           include=r"·\s*(research|engineering)\b", affiliation="Cursor (Anysphere)"),
    Source("cognition", "Cognition Blog", "Cognition", "html", "https://cognition.com/blog", "industry_blog", ("llm",),
           link_pattern=r"^https://cognition\.com/blog/[a-z0-9][a-z0-9-]+/?$",
           exclude=r"/blog/(page|category)/|\$\d|[Ff]unding|[Rr]aises|[Vv]aluation|[Hh]iring|[Pp]artner|[Cc]ustomer",
           affiliation="Cognition"),
    Source("baseten", "Baseten Engineering Blog", "Baseten", "sitemap", "https://www.baseten.co/sitemap.xml",
           "industry_blog", ("llm",), link_pattern=r"^https://www\.baseten\.co/blog/[a-z0-9][a-z0-9-]+/?$",
           exclude=r"/blog/category/|announc|funding|series-|partner|webinar|customer", affiliation="Baseten"),
    Source("epoch", "Epoch AI", "Epoch AI", "rss", "https://epoch.ai/atom.xml", "industry_blog", ("llm",),
           exclude=r"^Gradient Updates|Newsletter|podcast|/data-insights/|/gradient-updates/", affiliation="Epoch AI"),
    Source("metr", "METR Blog", "METR", "rss", "https://metr.org/feed.xml", "industry_blog", ("llm",), affiliation="METR"),
    Source("alignmentforum", "AI Alignment Forum", "Alignment Forum", "rss",
           "https://www.alignmentforum.org/feed.xml?view=frontpage-rss&karmaThreshold=40", "industry_blog", ("llm",)),
    Source("transformercircuits", "Transformer Circuits Thread", "Transformer Circuits", "rss",
           "https://transformer-circuits.pub/feed.xml", "industry_blog", ("llm",), max_age_days=None,
           exclude=r"Circuits Updates|[Pp]riorities [Uu]pdate", affiliation="Anthropic"),
    Source("lilianweng", "Lil'Log (Lilian Weng)", "Lil'Log", "rss", "https://lilianweng.github.io/index.xml",
           "industry_blog", ("llm",), max_age_days=None, authors=("Lilian Weng",)),
    Source("chiphuyen", "Chip Huyen", "Chip Huyen", "rss", "https://huyenchip.com/feed.xml", "industry_blog", ("llm",),
           max_age_days=None, authors=("Chip Huyen",)),
    Source("latentspace", "Latent Space", "Latent Space", "rss", "https://latent.space/feed", "industry_blog", ("llm",),
           exclude=r"^\[AINews\]|^\[LIVE\]|Podcast|^🔬|Meetup|^\[Paper Club\]|^Deep Dive on| — [A-Z][a-z]+ [A-Z]"),
    Source("aheadofai", "Ahead of AI (Sebastian Raschka)", "Ahead of AI", "rss", "https://magazine.sebastianraschka.com/feed",
           "industry_blog", ("llm",), exclude=r"Research Papers in|AI Research Highlights|^Ahead of AI #",
           authors=("Sebastian Raschka",)),
    Source("carlini", "Nicholas Carlini", "Carlini", "rss", "https://nicholas.carlini.com/writing/feed.xml",
           "industry_blog", ("llm",), max_age_days=None, authors=("Nicholas Carlini",)),
    Source("aisnakeoil", "AI Snake Oil / AI as Normal Technology", "AI Snake Oil", "rss", "https://www.normaltech.ai/feed",
           "industry_blog", ("llm",), authors=("Arvind Narayanan", "Sayash Kapoor"), affiliation="Princeton University"),
]

SCHOLAR_BLOGS = [
    Source("argmin", "arg min blog (Ben Recht)", "arg min", "rss", "https://www.argmin.net/feed", "scholar_blog",
           ("stat", "llm"), max_age_days=None, authors=("Ben Recht",), affiliation="UC Berkeley", scholar="Ben Recht"),
    Source("francisbach", "Machine Learning Research Blog (Francis Bach)", "F. Bach blog", "rss",
           "https://francisbach.com/feed/", "scholar_blog", ("stat", "llm"), max_age_days=None,
           authors=("Francis Bach",), affiliation="Inria / École Normale Supérieure", scholar="Francis Bach"),
    Source("crfm", "Stanford CRFM Blog", "Stanford CRFM", "rss", "https://crfm.stanford.edu/feed.xml", "scholar_blog",
           ("llm",), max_age_days=None, affiliation="Stanford CRFM", scholar="Percy Liang"),
    Source("truthfulai", "Truthful AI", "Truthful AI", "html", "https://truthful.ai/", "scholar_blog", ("llm",),
           link_pattern=r"^https://truthful\.ai/(papers|blog|posts|research)/[a-z0-9][a-z0-9-]+/?$", max_age_days=None,
           affiliation="Truthful AI", scholar="Owain Evans"),
    Source("owainevans", "Owain Evans", "Owain Evans", "html", "https://owainevans.github.io/", "scholar_blog", ("llm",),
           link_pattern=r"^https://(owainevans\.github\.io/blog/[a-z0-9_-]+\.html|arxiv\.org/abs/\d{4}\.\d{4,5})",
           max_age_days=None, authors=("Owain Evans",), affiliation="Truthful AI / UC Berkeley", scholar="Owain Evans"),
    Source("ermon", "Ermon Group Blog (Stanford)", "Ermon Group", "rss", "https://ermongroup.github.io/blog/feed.xml",
           "scholar_blog", ("llm", "stat"), max_age_days=None, affiliation="Stanford University", scholar="Stefano Ermon",
           url_fix=((r"^.*ermongroup\.github\.io/blog/blog/", "https://ermongroup.github.io/blog/"),)),
    Source("sail", "Stanford AI Lab Blog", "SAIL Blog", "html", "https://ai.stanford.edu/blog/", "scholar_blog", ("llm",),
           link_pattern=r"^https://ai\.stanford\.edu/blog/[a-z0-9][a-z0-9-]+/?$",
           exclude=r"/blog/(page|tag|category|feed|about|subscribe)|conference|neurips-20|icml-20|iclr-20|acl-20|emnlp-20|cvpr-20|corl-20",
           max_age_days=None, affiliation="Stanford AI Lab"),
    Source("minregret", "Minimizing Regret (Elad Hazan group)", "Minimizing Regret", "html", "https://www.minregret.com/blog/",
           "scholar_blog", ("llm", "stat"), link_pattern=r"^https://www\.minregret\.com/\d{4}/\d{2}/\d{2}/[^/]+\.html$",
           max_age_days=None, affiliation="Princeton University", scholar="Elad Hazan"),
    Source("ehazan", "Elad Hazan", "Elad Hazan", "html", "https://www.ehazan.com/", "scholar_blog", ("llm", "stat"),
           link_pattern=r"^https://arxiv\.org/abs/\d{4}\.\d{4,5}", max_age_days=None, per_day=2,
           authors=("Elad Hazan",), affiliation="Princeton University", scholar="Elad Hazan"),
]

ALL_FEEDS = BUSINESS_BLOGS + INDUSTRY_BLOGS + SCHOLAR_BLOGS

# --------------------------------------------------------------------------- curated scholars


@dataclass(frozen=True)
class Scholar:
    name: str
    openalex_ids: tuple[str, ...]
    arxiv_query: str                           # arXiv API search_query ("" = OpenAlex only)
    priority: str                              # "high" | "regular"
    topics: tuple[str, ...]                    # routing preference; first = default pool
    affiliation: str
    institution_hints: tuple[str, ...] = ()    # for merged/noisy OpenAlex profiles: require one of these
    subfield_gate: tuple[str, ...] = ()        # optional: only works in these OpenAlex subfields
    note: str = ""


_CS = "(cat:cs.LG OR cat:cs.CL OR cat:cs.AI OR cat:cs.GT OR cat:stat.ML OR cat:cs.CY)"
CURATED_SCHOLARS = [
    # --- high priority: statistics, economics, evaluation, calibration, games, alignment
    Scholar("Percy Liang", ("A5025255782",), 'au:"Percy Liang"', "high", ("llm",), "Stanford"),
    Scholar("Owain Evans", ("A5089789418",), 'au:"Owain Evans"', "high", ("llm",), "Truthful AI / UC Berkeley"),
    Scholar("Ben Recht", ("A5012870568",), 'au:"Benjamin Recht"', "high", ("stat", "llm"), "UC Berkeley"),
    Scholar("Francis Bach", ("A5001483226",), 'au:"Francis Bach"', "high", ("stat", "llm"), "Inria / ENS"),
    Scholar("Aaron Roth", ("A5057693522", "A5127823914"), f'au:"Aaron Roth" AND {_CS}', "high", ("stat", "econ", "llm"),
            "University of Pennsylvania"),
    Scholar("James Zou", ("A5005779176", "A5004953153"), f'au:"James Zou" AND {_CS}', "high", ("llm", "stat"), "Stanford"),
    Scholar("He He", ("A5100775952",), "", "high", ("llm",), "NYU",
            institution_hints=("I57206974",), subfield_gate=LLM_SUBFIELDS,
            note="arXiv's phrase search cannot isolate this name: OpenAlex author ID only, NYU-affiliated works."),
    Scholar("Peter Henderson", ("A5049073875",), f'au:"Peter Henderson" AND {_CS}', "high", ("llm", "econ"), "Princeton"),
    Scholar("Elad Hazan", ("A5024431603",), 'au:"Elad Hazan"', "high", ("llm", "stat"), "Princeton"),
    # --- regular tracking: AI frontier, multimodal, reasoning, safety, systems
    Scholar("Stefano Ermon", ("A5091179481",), 'au:"Stefano Ermon"', "regular", ("llm", "stat"), "Stanford"),
    Scholar("Jure Leskovec", ("A5091272738", "A5127815094"), 'au:"Jure Leskovec"', "regular", ("llm",), "Stanford"),
    Scholar("Yi Ma", ("A5062841020",), "", "regular", ("llm",), "HKU / UC Berkeley",
            institution_hints=("I95457486", "I889458895"), subfield_gate=LLM_SUBFIELDS,
            note="Merged OpenAlex profile and a very common name: affiliation-gated, no arXiv name query."),
    Scholar("Paul Liang", ("A5086233510", "A5126422075", "A5129779649"), 'au:"Paul Pu Liang"', "regular", ("llm",), "MIT"),
    Scholar("Yejin Choi", ("A5102992157",), f'au:"Yejin Choi" AND {_CS}', "regular", ("llm",), "Stanford / NVIDIA"),
    Scholar("Tengyu Ma", ("A5101821970",), 'au:"Tengyu Ma"', "regular", ("llm", "stat"), "Stanford",
            subfield_gate=LLM_SUBFIELDS + (SUBFIELD_STATS,), note="Noisy institutions on the profile: subfield-gated."),
    Scholar("Azalia Mirhoseini", ("A5070731184",), 'au:"Azalia Mirhoseini"', "regular", ("llm",), "Stanford"),
    Scholar("Mengye Ren", ("A5112603339",), 'au:"Mengye Ren"', "regular", ("llm",), "NYU"),
    Scholar("Tianle Cai", ("A5083555133",), 'au:"Tianle Cai"', "regular", ("llm",), "Princeton"),
    Scholar("Dawn Song", ("A5019426968", "A5102480144", "A5144821151", "A5102160255"), f'au:"Dawn Song" AND {_CS}',
            "regular", ("llm",), "UC Berkeley"),
    Scholar("Yuzhe Yang", ("A5036229509",), f'au:"Yuzhe Yang" AND {_CS}', "regular", ("llm",), "UCLA"),
]
SCHOLAR_RECENT_DAYS = 120          # "latest papers" window
SCHOLAR_CLASSIC_MIN_CITES = 300    # "classic highly-cited works"
SCHOLAR_ARXIV_DAYS = 60

# Subfield -> topic routing for scholar works (OpenAlex primary_topic.subfield.id)
SUBFIELD_TOPIC = {SUBFIELD_STATS: "stat", SUBFIELD_DECISION_STATS: "stat", SUBFIELD_ECON: "econ", "2003": "econ",
                  "1402": "econ", "1403": "econ"}

# Keywords that route a mixed-topic item (scholar blog post / scholar paper) to a pool
ROUTE_KEYWORDS = {
    "llm": r"\b(LLMs?|language models?|transformers?|GPT|chatbots?|agents?|alignment|interpretab|RLHF|benchmarks?|"
           r"neural net|deep learning|diffusion|AI\b|artificial intelligence|reasoning models?|tokens?|pretrain)",
    "econ": r"\b(economic|market|price|pricing|auction|mechanism design|incentive|labor|firm|trade|monetary|"
            r"welfare|collusion|contract|equilibri)",
    "stat": r"\b(statistic|estimat|inference|hypothesis|regression|bayes|conformal|bootstrap|variance|"
            r"confidence interval|p-values?|causal|sampling|probabilit|calibrat|kernel|convex)",
}

# --------------------------------------------------------------------------- misc

RUN_HOUR_ET = 5                       # publish at/after 05:00 America/New_York
FEEDBACK_PATH = "feedback.json"
TASTE_PATH = "taste_profile.md"
TASTE_PLACEHOLDER = "（暂无反馈：在文章底部点 👍/👎 并「同步偏好」后，画像会在下一次每日更新时自动生成。）"
