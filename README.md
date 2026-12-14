# 两站之间 · Between Stations

给地铁通勤准备的离线优先个人阅读站。每天美东时间 05:00，GitHub Actions 从统计、经济、AI 三个方向的顶刊、预印本、学者博客和业界研究博客里挑 6 篇（stat 2 / econ 2 / llm 2），每篇写成中英双语 × 科普版 / 进阶版四个版本，发布到 GitHub Pages。手机「添加到主屏幕」后，整个文章库连同公式字体都缓存在本机，没信号也能读。旧文章不会自动删除：首页底部「全部往期」按日期列出每一期，右上角 ★ 是收藏夹；不想留的文章可以在文章页点「删除这篇」。读完了而第二天的还没到，可以在首页点「再来一篇」，大约 10 分钟后多一篇。

每篇都依据原文全文撰写：论文要拿到完整正文（到参考文献为止，参考文献和附录不读），写作前先逐节做阅读笔记，代码核对笔记里的原文引文覆盖了正文从头到尾的每一部分；只找得到摘要的论文、只有导语的付费文章一律不选。

<p>
<img src="docs/screenshots/home-mobile-light.png" width="250" alt="首页（浅色）">
<img src="docs/screenshots/article-mobile-dark.png" width="250" alt="进阶版文章与公式（深色）">
</p>

## 一、部署（约 10 分钟）

1. **建仓库并推送代码**：在 GitHub 新建仓库（例如 `between-stations`），把本目录全部推到 `main` 分支。

   ```bash
   git init -b main && git add -A && git commit -m "Initial commit"
   ```

   ```bash
   git remote add origin https://github.com/<用户名>/between-stations.git
   ```

   ```bash
   git push -u origin main
   ```

   免费账户的 Pages 只支持公开仓库。公开意味着 `feedback.json` 和 `taste_profile.md` 也能被别人看到；介意的话见第三节的私有反馈仓库。

2. **开启 Pages**：仓库 Settings → Pages → Build and deployment → Source 选 **GitHub Actions**。

3. **生成 Claude 订阅 token**（每天的选稿和写作用你的 Claude 订阅额度，不按 API 计费）。在自己电脑的终端里安装 Claude Code（Windows 见 [安装文档](https://code.claude.com/docs/en/setup)）：

   ```bash
   curl -fsSL https://claude.ai/install.sh | bash
   ```

   然后生成一个有效期一年的 token：

   ```bash
   claude setup-token
   ```

   浏览器里登录你的 Claude 账号（Pro、Max 等付费订阅）后，终端会打印 token，只显示这一次。不要把它贴到聊天或任何文件里，直接放进下一步的 Secret。

4. **添加 Secrets**：仓库 Settings → Secrets and variables → Actions → New repository secret。

   | 名称 | 是否必填 | 说明 |
   |---|---|---|
   | `CLAUDE_CODE_OAUTH_TOKEN` | 二选一 | 上一步的订阅 token（推荐） |
   | `ANTHROPIC_API_KEY` | 二选一 | 改用 API 按量付费时填写（console.anthropic.com）；两个都设时优先用订阅 |
   | `OPENALEX_API_KEY` | 推荐 | OpenAlex 免费密钥，随机抽样和学者论文检索更稳定 |
   | `CONTACT_EMAIL` | 可选 | 以“礼貌池”身份访问 OpenAlex / Crossref 时附带的联系邮箱 |

5. **第一次运行**：Actions → **Daily edition** → Run workflow → 选 `publish`。大约 20–40 分钟后完成，网址是 `https://<用户名>.github.io/<仓库名>/`。此后每天美东 05:00 自动更新。
   - 推送代码时会先自动部署一次（带 7 篇示例文章）。如果那时还没开启 Pages，这次部署会失败；开启后在该运行页面点 Re-run 即可。
   - 想先看看生成质量又不发布：选 `dry-run`，结果 JSON 在该次运行页面的 Artifacts 里。

6. **装到手机**：iPhone 用 Safari 打开网址 → 分享 → 添加到主屏幕；Android 用 Chrome → 菜单 → 安装应用。打开一次后即可完全离线阅读。iOS 可能清除长期未访问、且没有添加到主屏幕的网站的离线数据，所以请务必添加到主屏幕。

手动运行的七个选项：

| action | 作用 |
|---|---|
| `publish` | 生成今天这一期（已存在则跳过）并部署 |
| `extra` | 给最新一期再加 1 篇（`topic` 选 `any` / `classic` / `stat` / `econ` / `llm`），就是网站上的「再来一篇」 |
| `regenerate` | 重写今天这一期 |
| `dry-run` | 完整试跑，不提交也不部署，结果在 Artifacts |
| `deploy-only` | 不生成，只重新部署网站 |
| `add` | 把你点名的论文写成文章，加进最新一期（填 `papers`，见下） |
| `reviews` | 给网站上已有的 AI 论文补上 OpenReview：录用它的会议（例如「NeurIPS 2026 · Poster」）、论坛链接，有公开审稿时补写「审稿人怎么看」（日更每天也会顺带做，见「审稿」一节） |

**指定论文（`add`）**：`papers` 里每篇写「主题 论文号 [全文 PDF 链接]」，多篇用 `;` 隔开，一次最多 4 篇。主题是 `stat` / `econ` / `llm`；论文号可以是 DOI、arXiv 号或 OpenAlex 号（直接粘贴 doi.org 或 arxiv.org 链接也行）。期刊版要付费的论文，可以附上作者主页等处公开的 PDF 链接，会最先尝试它。例如：

```
econ 10.1093/restud/rdag130 https://michaelgibilisco.com/papers/draft_data_manipulation.pdf; llm 2611.10110
```

规则和每日选稿一样：拿不到完整正文就不写，照样逐节通读、写文献与贡献，通过同样的检查。文章卡片上标「读者指定」。已经在网站上的论文会跳过；以前删掉的论文可以这样加回来（换一个新的文章编号，旧的删除记录不会再把它删掉）。整次运行预算 50 分钟，工作流步骤最长 60 分钟。

## 二、偏好同步：👍 / 👎 → `feedback.json` → 品味画像

1. **生成 token**：GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token。
   - Repository access：**Only select repositories**，只选本仓库。
   - Repository permissions：**Contents → Read and write**（Metadata 只读会自动带上）；想在手机上用「再来一篇」，再加 **Actions → Read and write**。其余都不给。
   - 网站「设置」里有一个预选好这两项权限的新建链接，仓库仍需自己选。已有的 token 也可以在 GitHub 的 token 页面点 Edit 补上 Actions 权限，token 本身不变。
   - 过期时间自定；到期后在网站设置里换新的即可。
2. **在手机上填一次**：网站右上角「设置」→ GitHub 同步。所有者和仓库名会按网址自动填好，分支 `main`，文件 `feedback.json`；粘贴 token 后点「测试连接」。
3. **日常使用**：读完在文章底部点 👍 喜欢 / 👎 不感兴趣，可加标签（如「直觉很棒」「太偏技术」）和一句话。离线时先存在本机队列，有网时点顶部「同步偏好」合并写入 `feedback.json`。
4. 第二天的流水线发现新反馈后，先把它提炼成不超过 200 字的 `taste_profile.md`，再用于 60% 的「偏好精选」名额。
5. **再来一篇**：首页今日精选下面（全部读完时在最上面）有「读完了？再来一篇」，选 统计 / 经济 / AI / 经典 / 随便（经典 = 统计或经济方向发表 10 年以上的高被引论文）。网站用这个 token 启动一次工作流（action `extra`），从当天的候选池里现挑现写一篇，加进最新一期，大约 10 分钟；页面会显示进度，写好后提示「新的一篇到了」，卡片上标「加更」。一次只能排一篇；第二天 05:00 的新一期不受影响。生成中随时可以点「停止生成」；超过 15 分钟会提示「比平时慢」。一次运行最多约 35 分钟（见第七节），没成功时页面会写明原因：订阅额度暂时用完、Claude 登录失效、Claude 太慢或繁忙，或这次没有候选通过质量检查。如果文章已经写好、只是发布到网站这一步失败（GitHub 那边的临时故障），页面会这样说明，并给出「重新发布」按钮。
6. **删除文章**：文章页最底下（「收藏 · 随机换一篇 · 返回目录」下面）有一个不起眼的「删除这篇」，点了先弹出确认。删除后它立刻从首页、往期、收藏、主题筛选和随机抽取里消失，回到你打开它之前的列表；弹出的提示里 6 秒内可以「撤销」，之后在「设置」最下面的「已删除的文章（N）」里也能「恢复」，直到网站数据里真正删掉它为止。直接打开已删除文章的链接，会显示「这篇已从网站删除」和「恢复」。存了 Token 的话，删除和恢复会在几秒后自动同步到 `feedback.json` 的 `removed` 字段（按时间以最后一次操作为准；没网时等联网后再同步），不用点「同步偏好」；没存 Token 就在本机排队，等你点「同步偏好」。别的设备同步后也会隐藏。下一次工作流运行（任意一次：日报、「再来一篇」；当天的日报已发布时，定时任务会单独跑一次只做删除的短运行）会把它从网站数据里彻底删掉，此后就不能恢复了；`history.json` 仍记着它，以后不会再被选中。
7. **收藏也一起同步**：卡片右上角的 ☆、文章顶部和底部的「☆ 收藏」都能收藏，右上角 ★ 进入「我的收藏」。收藏的增减会随「同步偏好」写进 `feedback.json` 的 `favorites` 字段（按时间以最后一次操作为准）；换手机或清了浏览器数据后，填好 token 点一次「同步偏好」就能恢复。

token 的边界：

- token 只存在这台手机的 localStorage 里，只发往 `api.github.com`，不进代码也不进仓库。随时可以在 GitHub 的 token 页面撤销。
- Fine-grained token 最细只能做到「一个仓库 + Contents 读写」，**无法限定到单个文件**；网站代码只读写 `feedback.json` 这一个文件。
- Actions 读写权限让这个 token 能启动、取消、重跑本仓库的工作流，但不能修改工作流文件（那需要单独的 Workflows 权限）。网站只用它启动 `extra`、查看那次运行的状态和失败原因，在你点「停止生成」时取消那次运行，以及在你点「重新发布」时重跑那次运行里失败的部署。
- **私有反馈仓库（可选）**：如果不想公开反馈，或不想让手机上的 token 能写网站仓库，可以另建一个私有仓库（如 `bs-feedback`），让 token 只授权这个仓库，并在网站设置里把仓库名改成它。然后在本仓库 Settings → Secrets and variables → Actions：
  - Variables 加 `FEEDBACK_REPO`，值为 `<用户名>/bs-feedback`；
  - Secrets 加 `FEEDBACK_TOKEN`，可以是另一个只对该私有仓库有 Contents 只读权限的 token。

## 三、每日流水线

```
feedback.json ──(有新反馈)──▶ taste_profile.md（≤200 字）
            └──(读者删除的文章)──▶ 先从网站数据里删掉
信源 ─▶ 三个候选池（stat ~24 / econ ~24 / llm 34），用 history.json 去重，只留能拿到全文的候选
      └─ 每个名额独立掷骰：60% 偏好精选（注入画像）/ 40% 随机探索（不注入），记入 selection_mode
         └─ 主编选 1 篇 ─▶ 取完整正文（拿不到就换一篇）─▶ 逐节阅读笔记 ─▶ 双语双深度写作
            ─▶ 质检：笔记是否读完全文 + 写作规则（最多修订 2 次）
            └─ 不合格就换一篇候选，每个名额最多试 4 篇
发布：site/data/articles.json（最近 3 期全文 + 全部目录）+ site/data/archive/YYYY-MM-DD.json（每期一个分片）
```

候选池每天按新的随机种子重新组装：

| 主题 | 池子 | 构成（约数） |
|---|---|---|
| stat · 2 篇 | 24 | AoS（含前身 AMS）/ JASA / Biometrika / JRSS-B 的经典随机抽样 9 + 最新文章 6；学者博客 3；精选学者论文 3；余下名额从各类补足 |
| econ · 2 篇 | 24 | Top-5 的经典随机抽样 8 + 最新 5；顶尖机构的 arXiv econ.TH / NBER 工作论文 3；商业博客 4；学者论文 2；余下名额从各类补足 |
| llm · 2 篇 | 34 | arXiv cs.AI/CL/LG/GT 与 OpenAlex（顶校、顶级实验室、顶会门控 + 重点方向检索）8；顶会/顶刊论文 8（见下）；精选学者论文 4；业界研究博客 9；学者博客 5 |

期刊只走官方 RSS、Crossref API（按 `published-online` 倒序）和 OpenAlex（`sample` + 每日随机 `seed`），不爬期刊网页。

### 顶会 / 顶刊论文：NeurIPS、ICML、ICLR、COLT、ALT、JMLR

`pipeline/sources/venues.py`，和原有信源并列进入 llm 候选池（约 8 篇），每天的 2 篇 AI 文章里至少 1 篇来自这里（`VENUE_MIN_PER_DAY`，和经典保底一样由代码保证）。

- **NeurIPS / ICML / ICLR 2020 年以后**：读会议官网公开的录用论文数据（`<会议>.cc/static/virtual/data/<会议>-<年份>-orals-posters.json`，结构化 JSON，不是爬网页）。每天随机挑 2 个「会议-年份」，按 Oral 0.5 / Spotlight 0.3 / Poster 0.2 的权重抽论文。Oral 是大会口头报告，录用论文里最靠前的一小批，所以权重最高；进池时 Oral 排在最前，主编看到的卡片上也标着「会议评级：Oral」，提示词要求同等条件下优先 Oral。
- **更早的 NeurIPS / ICML / ICLR，以及 COLT、ALT、JMLR**：这些没有可用的 Oral 数据（会议数据 2020 年起才有；COLT、ALT、JMLR 没有 Oral 之分），改用 OpenAlex 的高被引随机抽样：NeurIPS / ICML / ICLR 2019 年及以前被引 >300，COLT / ALT 被引 >80，JMLR 被引 >150。
- **全文**：每篇都要能拿到全文：会议论文集 PDF（NeurIPS、2024 年起的 ICLR、PMLR 上的 ICML / COLT / ALT、JMLR）或 arXiv 版本。OpenReview 对自动访问要求人机验证，所以不用它的 PDF，2023 年及以前的 ICLR 论文靠 arXiv 版本；当年的会议还没有论文集，也靠 arXiv。OpenAlex 偶尔把论文挂错期刊或会议（例如把 ICML 论文记成 JMLR），只有论文链接能对上这个会议或期刊时才收。

### 学者博客与精选学者池（补充需求）

- **学者 / 课题组博客**：argmin（Ben Recht）、Francis Bach、Stanford CRFM、truthful.ai 与 owainevans.github.io、Ermon Group、Stanford SAIL、Elad Hazan（ehazan.com、minregret.com）。
- **`CURATED_SCHOLARS`**：Percy Liang、Owain Evans、Ben Recht、Francis Bach、Aaron Roth、James Zou、He He、Peter Henderson、Elad Hazan（高优先级），以及 Stefano Ermon、Jure Leskovec、Yi Ma、Paul Liang、Yejin Choi、Tengyu Ma、Azalia Mirhoseini、Mengye Ren、Tianle Cai、Dawn Song、Yuzhe Yang。
  - 按 OpenAlex Author ID 追踪近 120 天的新作和被引 ≥300 的经典，并辅以 arXiv 作者检索。
  - 按学科自动归入 stat / econ / llm，同样用 `history.json` 去重。
  - 重名风险高的学者（He He、Yi Ma）只用 OpenAlex，并加机构和学科门控。
- **主编额外规则**：淘汰纯底层工程、硬件实现和细枝末节的定理微调；优先有清晰统计/概率直觉、评测方法论、概率校准、人机协作、数据定价、博弈激励、安全对齐或宏观范式启发的文章。
- **博客优先**：同一项研究既有学者博客又有 arXiv 论文时保留博客，论文作为「相关论文」附在来源信息里。`source_url` 永远是真实抓到的链接。
- **优雅降级**：每个信源单独抓取，失败只记日志不中断。Actions 运行摘要里有信源健康表；某个主页改版只会让它当天缺席。

### 只用全文，并且读完

- **候选池只留能拿到全文的**：arXiv 论文、能真正下载到 PDF 的开放获取论文（每个链接先下几 KB 确认是 PDF，出版社的「PDF」链接常常其实是登录页）、正文完整的博客（至少 3000 字符）；只有摘要的论文直接出局。**论文自己的介绍页**（标题和它链接的 arXiv 论文相同，比如 Truthful AI 的 /papers/ 页面，通常只有一段摘要那么长）当作那篇论文，读 arXiv 上的全文；同一项工作既有网页又有论文时，也读论文。经典随机抽样只抽 OpenAlex 标为开放获取的论文，并尝试它知道的每一个公开副本（机构知识库、NBER、arXiv）。
- **完整正文**：论文的正文从开头一直到参考文献之前；参考文献和附录不读（附录在参考文献前面的 JMLR 格式也能识别）。优先用 arXiv 的 HTML 版（公式保留为 LaTeX），否则读 PDF 的每一页；页数来自 PDF。找不到正文结尾、正文太短（不像完整论文），或长到一次读不完（超过 22 万字符），都算拿不到全文，换一篇。付费博客只有公开页面上有完整正文时才用。
- **先读完再写**：写作结果的第一部分是阅读笔记，按正文顺序逐节记录：这一节的标题、从这一节逐字复制的一句原文、这一节讲了什么。代码把每句引文放回正文里定位，把正文平均切成 3–12 段（按长度），要求每一段都有引文、最后一句引文来自正文最后 15%（结论部分）；找不到的引文不算数。没读完就退回重读，写明是哪几部分没读到。
- **文献与贡献**：笔记里还要写「之前的文献做了什么」和「这篇的贡献」；进阶版第一节里有一个小标题「已有文献与本文贡献」（英文 Prior Work and Contribution），用 2–4 句讲清楚，作者和年份只能来自正文和参考文献列表；科普版用一两句大白话带过。
- 文章页的来源信息里会写「已通读正文 N 页（不含参考文献和附录）」（博客写「已通读全文（约 N 千字）」）。之前的旧文章没有这一行。读的那份全文不在「阅读原文」打开的网站上时（例如 arXiv 版、作者主页上的 PDF），后面会多一个「读的版本」链接；论文有 DOI 时还会注明「可能和正式发表版略有不同」。
- **参考文献列表**：和正文一起交给写作，但只用来核对人名和年份，不要求通读。上限从 2.5 万字符提高到 12 万字符，正常论文的整个列表都放得下；只有把附录误当成参考文献的极端情况才会被截断。

### 审稿：AI 论文看 OpenReview

- **AI 论文（llm）**：拿到全文之后，流水线去 OpenReview 找这篇论文的论坛（先按标题，标题改过的就再比对摘要；会议链接或读者在 `add` 里给的 OpenReview 链接优先；同一篇论文有好几个论坛时，主会议录用的优先，其次是主会议还在审的投稿，workshop 的最后），把公开的审稿意见（含打分）、作者回复、元评审和录用决定交给写作。进阶版第四节末尾多一个小标题「审稿人怎么看（OpenReview）」（英文 What the Reviewers Said (OpenReview)），概括审稿人肯定了什么、质疑了什么、作者怎么回应、结果如何（录用 / 拒稿 / 还在审）。文章页的来源信息里会多一个「OpenReview 审稿记录 ↗」按钮，直接打开论坛。
  - 只有 OpenReview 上真有公开记录的论文才有这一节：ICLR（各年，包括公开的拒稿）、NeurIPS（2021 年起）、TMLR 等，ICML 2025 的录用论文也有（2026-12-04 实测，例如 Emergent Misalignment 有 4 份审稿意见和作者回复）；更早的 ICML 一般不公开审稿意见，纯 arXiv 预印本没投这些会议的也没有。
  - 还在审稿中的论文（例如 ICLR 2027 的投稿）审稿意见本身往往还不公开，只能看到作者的回复，回复里会逐条引用审稿人的意见；文章会写明这一点。
  - OpenReview 对自动访问的大部分接口（包括它的网页和 PDF）都要求人机验证，GitHub 的服务器也一样（2026-12-04 实测），只有搜索接口正常回答。所以全部记录都通过搜索拿：论坛里的回复按标题关键词和审稿人编号（作者回复的标题里会写 Response to Reviewer xxxx）在这个会议里搜。搜索不保证返回每一条回复，没搜到的审稿意见会告诉写作「这一份没有取到」，不让它猜。不绕过人机验证。
  - OpenReview 的搜索限速：新接口每分钟 20 次，2023 年及以前的会议用的旧接口每分钟 5 次。流水线按这个节奏发请求，一篇论文一般 10 次左右（新会议约半分钟，旧会议约 1–2 分钟），每篇最多 2.5 分钟；被限速或出错时就用已经拿到的部分，找不到就不写这一节，文章照常发布。
- **录用的会议**：论文常常是从 arXiv 抽到的，但 OpenReview 上的记录会说明它最后被哪个会议录用、是 oral / spotlight 还是 poster（API 2 的 venueid 等于会议本身才算录用；投稿中、被拒、撤稿和 workshop 都不算）。这时卡片和来源信息显示录用它的会议，例如「ICML 2025 · Oral」「NeurIPS 2026 · Poster」，而不是 arXiv；读的若是 arXiv 版，来源信息会注明「读的是 arXiv 版（可能和正式发表版略有不同）」。会议本身的信源（NeurIPS / ICML / ICLR 的录用列表）选出的论文本来就带着这个评级。
  - 录用了但没有公开审稿的（例如更早的 ICML），按钮叫「OpenReview 页面 ↗」，进阶版也不加「审稿人怎么看」。
- **已经在网站上的 AI 论文**：每天日更发布之后（或手动运行 `reviews`），流水线会去查网站上 AI 论文的 OpenReview 记录：从没查过的立刻查；会议还没有定论（还在审，或录用了但审稿意见没公开）的每 7 天再查一次，文章发布后最多查 180 天。查到录用就改成显示录用它的会议；有公开审稿的，单独请 Claude 只写「审稿人怎么看」这一小节（依据公开记录和文章本身，同样的数字与链接检查），放在进阶版第四节末尾，文章其余部分不动；之后录用决定出来或审稿记录有变化，这一小节会重写。每次最多补写 6 篇；没通过检查的小节下次再试，最多 3 次。

### 每日配额：每个主题 2 篇

- `DAILY_QUOTA = {"stat": 2, "econ": 2, "llm": 2}`，每天 6 篇（2026-12-05 起，此前是每个主题 4 篇）；stat / econ 候选池 24、llm 候选池 34，即「24 选 2」「34 选 2」。
- **经典随机抽样**：OpenAlex 原生随机抽样（`sample` + 当天的随机种子），只抽发表 10 年以上、被引超过 300 次的论文，并按 1950–1979 / 1980–1999 / 2000 年以后三个年代各抽一份，保证各个年代都有机会。（最早只要求被引 >20，抽到的多是冷门的窄题技术论文，主编几乎从不选，于是几乎全是新论文。）
- **经典保底**：统计、经济每天各至少 1 篇经典，即一半（`CLASSIC_MIN_PER_DAY`，发表满 `CLASSIC_MIN_AGE` = 10 年）。主编自己选够了就不干预；没选够时，最后的名额只给它看经典候选（该名额的最后一次尝试不限，名额不会因此空掉）。AI 方向按设计只看前沿，不设经典名额。
- 每一篇独立掷 60/40 骰子，各自记录 `selection_mode`。
- **llm 平衡约束**：每天的 AI 文章里至少 1 篇顶级学者或实验室的学术研究、至少 1 篇业界工程/研究博客、至少 1 篇顶会/顶刊论文（它同时算学术研究）。这是代码层面强制的：剩下的名额只够补齐时，主编只能看到缺的那几类。每天 2 篇时，这正好是 1 篇顶会/顶刊论文 + 1 篇业界博客。主编还会标注子方向，两篇不能是同一个子方向（`LLM_MAX_PER_SUBTOPIC` = 1）。
- 首页「今日精选」按 统计 / 经济 / AI 分组显示当天全部 6 张卡片（「再来一篇」加的也在里面）。

### 防幻觉

- 链接、作者、年份和期刊全部来自 API 或 RSS 的原始元数据。模型只负责写作，正文里出现的链接会被清除。
- 只用全文：见上面「只用全文，并且读完」。较短的博客文章（不到 6000 字符）还会先联网核实，带来源 URL 的核实笔记一并交给写作。2026-12-04 之前有 3 篇依据摘要写成的文章，已经删除；同一天还发现 Truthful AI 的论文介绍页（约 1700 字符）被当成博客文章通过了检查（Value Leakage 这篇就是这样写成的），这篇也已删除，介绍页现在一律换成论文全文来读。
- **质检规则**：
  - 固定小节标题（字数只是写作参考，没有上限：科普版中文约 1200–1800 字、进阶版约 2000–3200 字，比最初的区间高了约一半，因为进阶版现在多了文献、审稿两个小节；不做检查，不会因为长短退回重写）；
  - 禁用营销腔（“震惊”“颠覆”等）；
  - 公式必须能被 KaTeX 渲染；
  - 数字必须能在原文里找到：进阶版逐个核对，科普版核对百分比、小数、年份和大数。
- 不合格最多修订 2 次，仍不合格就换一篇候选。

## 四、配置

仓库 Variables（Settings → Secrets and variables → Actions → Variables），都可以不设：

| 变量 | 默认 | 作用 |
|---|---|---|
| `BS_LLM` | 空 | 空 = 有订阅 token 就用订阅，否则用 API；`api` / `claude-code` 强制其中一种 |
| `BS_MODEL` | 空 | 固定模型（ID 或 `opus`、`sonnet` 这类别名）；留空时用最新的 Opus 系列模型 |
| `BS_EFFORT_WRITER` | `high` | 写作的 effort，改成 `medium` 更省钱 |
| `BS_EFFORT_EDITOR` | `medium` | 选稿的 effort |
| `BS_WEB_RESEARCH` | `1` | 设为 `0` 关闭短博客文章的联网核实 |
| `FEEDBACK_REPO` | 空 | 反馈放在另一个仓库时填 `owner/repo` |

其余参数都在 `pipeline/config.py`：配额 `DAILY_QUOTA`、探索比例 `EXPLOIT_PROB`、池子大小与构成 `POOL_SIZE` / `POOL_MIX`、期刊与博客列表、`CURATED_SCHOLARS`、禁用词，以及时限 `LLM_CALL_TIMEOUT` / `RUN_BUDGET_MIN`（见第七节）等。

## 五、用量与费用

每天约 30–40 次模型调用：选稿 12 次（每次约 8k–10k 输入 token），写作 12 次（整篇正文进提示词，每次约 2–7 万输入、1.5–2 万输出 token，含思考和阅读笔记）加少量修订，再加短博客文章的联网核实。每次运行的用量写在 Actions 运行摘要里。

- **订阅模式**（`CLAUDE_CODE_OAUTH_TOKEN`）：工作流在 GitHub 的服务器上运行官方 Claude Code（`claude -p`），用量计入你的订阅额度，不另外计费。调用集中在美东 05:00 后约 40 分钟；额度较紧的套餐可能占掉那个 5 小时窗口的一部分。运行摘要里的「按 API 价格折算」只是参考。token 有效期一年，到期在本机重新运行 `claude setup-token`，再更新 Secret。
- **API 模式**（`ANTHROPIC_API_KEY`）：按默认设置粗估 **US$6–10/天（约 $180–300/月）**，大头是写作的输出 token。
- 两种模式下，把 `BS_EFFORT_WRITER` 设为 `medium`、`BS_WEB_RESEARCH` 设为 `0`，或用 `BS_MODEL` 换更小的模型，都能明显降低消耗。
- 条款：Anthropic 文档说明 `claude setup-token` 生成的 token 可以用在 CI 等脚本环境；条款同时说明订阅额度按普通的个人使用设计，为他人提供产品或服务应改用 API key。本项目只供你个人阅读。

GitHub Actions 对公开仓库免费；私有仓库每天约用 40–70 分钟额度。

## 六、本地运行与测试

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
```

```bash
python -m pipeline.run_daily --mock
```

`--mock` 会真实抓取信源，但用假的写作结果代替模型调用，输出写到 `build/`，不动网站数据。其他常用命令：

| 命令 | 作用 |
|---|---|
| `python scripts/check_sources.py --pools` | 信源健康检查和候选池预览 |
| `BS_LLM=claude-code python -m pipeline.run_daily --dry-run` | 用本机已登录的 Claude Code 真实生成，但不写入网站 |
| `python -m pipeline.run_daily --extra 1 --topic llm` | 给最新一期加 1 篇（「再来一篇」；`--mock --dry-run` 可先试跑；`--budget-min` 改时间预算） |
| `python -m pipeline.run_daily --reviews` | 只更新网站上 AI 论文的 OpenReview 记录（录用的会议、论坛链接、「审稿人怎么看」；`--dry-run` 只查不写） |
| `python -m unittest discover -s tests -v` | Python 单元测试：时限与「提前结束」（用假的 `claude` 程序）、全文与通读检查、顶会信源、信源辅助函数；不联网 |
| `python -m http.server -d site 8000` | 本地预览 `http://localhost:8000` |
| `node tests/md.test.js` | Markdown 与公式渲染单元测试 |
| `node tests/e2e_offline.js` | Playwright 离线端到端测试（需要 playwright 和 Chromium） |
| `python scripts/stamp_sw.py` | 给 Service Worker 打版本（部署时自动执行） |

## 七、已知限制

- **时限**：正常情况下选稿约 10 秒、联网核实约 1–2 分钟、写作 2–5 分钟。每次调用 Claude 都有上限（选稿 6 分钟、核实 10 分钟、写作 15 分钟），整次运行也有预算（日更 105 分钟，「再来一篇」28 分钟，`reviews` 40 分钟），剩余时间不够写完一篇就不再开始新的；Claude Code 自己的 API 重试也限制为 3 次（它默认最多 10 次，每次可能等 3 分钟）。工作流步骤另有兜底：「再来一篇」35 分钟、日更 115 分钟。
- **提前结束**：订阅额度用完、Claude 登录失效、Claude 太慢或繁忙、没有候选通过质量检查时，运行会提前结束，Actions 运行页会多出一个红色的 `Stopped (…)` 步骤写明原因，网站的「再来一篇」也会显示同样的原因。日更提前结束时，已经写好的文章照常发布。
- **发布失败**：上传网站文件后，GitHub 偶尔会在半秒内回答「找不到 github-pages 制品」（2026-12-04 遇到过，是 GitHub 自己的延迟），于是部署失败，而文章其实已经提交进仓库。部署现在会在 20 秒、60 秒后各重试一次；仍然失败时，运行页会多出一个 `Stopped (deploy)` 步骤，「再来一篇」显示「重新发布」（重跑这次运行里失败的部署）。不处理也没关系：下一次部署（任何推送，或明早的日报）会把它一起发布，页面看到文章后也会自动改成「新的一篇到了」。
- **两次运行碰到一起**：生成任务一次只跑一个，后启动的排队等前一个跑完。以前排队的任务用的是它被启动那一刻的仓库内容，看不到前一个刚发布的文章，推送时两边改了同一期的数据，写好的文章就没能发布（2026-12-04 的一次「再来一篇」这样丢了）。现在排队的任务开工时先取仓库的最新内容；万一推送时仍然冲突，运行会失败并写明“nothing was published, run it again”，不会留下半截数据，再运行一次即可。
- **信源限流**：OpenAlex 按每日额度计费（UTC 午夜重置）。没设 `OPENALEX_API_KEY` 时，用的是 GitHub 服务器上大家共用的匿名额度，用完后 OpenAlex 会回「429，几小时后再来」。流水线遇到要求等待超过 30 秒的网站，本次运行就跳过它（经典论文、学者论文等候选会少一些），其他来源照常；以前这里会一直等下去。设一个自己的 `OPENALEX_API_KEY` 可以避开共用额度。每次下载最长 2 分钟，单个 PDF 的文字提取最长 1 分钟。
- OUP 旗下期刊的 RSS 常拒绝自动化访问：Biometrika、JRSS-B、REStud 直接用 Crossref 和 OpenAlex，QJE 的 RSS 失败时同样回退到它们。
- Money Stuff、The Diff 等付费博客的 RSS 只给开头；公开页面上没有完整正文（至少 3000 字符）就不进候选池，不凭标题补写。
- **全文覆盖**：统计、经济的老经典很多不是开放获取（例如 AEA 的 PDF 会挡自动下载，Project Euclid 的链接返回的是网页），只能选到有公开副本的那些，所以经典里较新的、有 arXiv 版本的会多一些。正文超过 22 万字符的超长论文会被跳过。
- **OpenReview**：它对自动访问要求人机验证，2023 年及以前的 ICLR 等只在 OpenReview 上有官方 PDF 的论文要靠 arXiv 版本；没有 arXiv 版本的就不选。审稿记录走它的搜索接口（见上面「审稿」一节），限速每分钟 20 次（旧接口 5 次）。
- **Oral 数据**：会议数据里 ICML 2020、ICLR 2020 没有标报告形式（全按 Poster 算），NeurIPS 2022 没有 Oral，ICML 2021 没有 Poster；这几届的权重只在已有的类别之间分配。2019 年及以前的会议，以及 COLT / ALT / JMLR，没有 Oral 之分，按被引次数挑。
- arXiv API 限速约每 3 秒一次。学者检索已合并为批量查询，偶发 429 会退避重试。
- **GitHub 定时任务会迟到**：GitHub 不保证定时任务准点。2026 年 12 月它启动这个仓库的定时任务一直晚 8–17 小时，每天 05:00 的一期实际到下午或晚上才出（12-05 中午 12:35，12-13 晚上 7:50）。所以工作流除了 05:00 的几个时间点，还每小时启动一次（`41 * * * *`）：不管晚多少，总有一次在 05:00 之后一小时内到，就由它出刊；其余的几秒钟就结束，不占「再来一篇」的排队位置。公开仓库的 Actions 不计时长，这些运行不花钱。公开仓库 60 天没有活动会暂停定时任务，每日的自动提交本身就算活动。
- GitHub Pages 有约 10 分钟的缓存，新一期可能稍晚出现；已打开的页面拿到新数据后会自动刷新目录。
- 自动化测试只在 Chromium 上跑过，iOS Safari 请用实机确认一次。

## 八、目录

```
site/                  网站（Pages 发布这个目录）
  index.html  manifest.json  sw.js
  assets/              app.js（单页应用）、md.js（Markdown + 公式）、app.css、boot.js、icons/
  vendor/katex/        本地 KaTeX（JS、CSS、字体，不用 CDN）
  data/                articles.json、archive/YYYY-MM-DD.json（流水线生成）
pipeline/              每日流水线（Python）
  config.py            配额、信源、学者池、质检参数
  sources/             openalex / crossref / arxiv / feeds（RSS、sitemap、HTML 索引）
  candidates.py        候选池组装与去重         editor.py    主编（60/40）
  sources/venues.py    NeurIPS / ICML / ICLR（会议录用数据）与 COLT / ALT / JMLR（OpenAlex）
  fulltext.py          完整正文（去掉参考文献和附录）   writer.py    阅读笔记、写作与修订
  validate.py          质检规则                 taste.py     反馈 → 品味画像
  store.py             数据文件读写             schedule.py  05:00 门控
  manual.py            读者指定的论文（add）
  sources/openreview.py  AI 论文在 OpenReview 上的公开审稿记录和录用会议（只用搜索接口）
  backfill.py          网站上已有的 AI 论文：补上录用会议、OpenReview 链接和「审稿人怎么看」
  run_daily.py         入口
scripts/               stamp_sw.py、check_sources.py、build_samples.py、katex_check.js、vendor_katex.sh、make_icons.py
samples/               7 篇示例文章的源文件（第一期正式内容发布时，网站上的示例自动下线）
tests/                 md.test.js、e2e_offline.js、test_*.py
feedback.json  history.json  taste_profile.md
.github/workflows/daily.yml
```
