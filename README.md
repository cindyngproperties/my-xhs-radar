# 📡 小红书爆款雷达

每月 1、11、21 号自动抓**小红书关键词搜索**(竞对账号暂停中)的爆款笔记 → 转录视频口播 → AI 拆解 → **改写成你自己语气的小红书笔记** → 生成可拖拽管理的网页。

跟 IG 爆款雷达是同一套做法,但**完全分开**:自己的网页、自己的 Supabase 数据库。

---

## 跟 IG 版有什么不一样

| | IG 雷达 | 小红书雷达 |
|---|---|---|
| 追踪什么 | 竞对账号 | 竞对账号 **+ 关键词**(例:满家乐、马来西亚陪读) |
| 爆款倍数 ×N | 跟这个账号自己的中位数比 | 竞对账号:跟账号自己比;关键词:跟同一个关键词的其他结果比 |
| 主要数字 | 赞、评论 | 赞、**收藏**、评论(小红书的收藏 = 干货,最值得看) |
| 卡片画面 | IG 官方播放器 | 笔记封面,点开就是小红书原笔记 |
| 我的稿 | 口播稿 | 小红书笔记:标题 + 封面大字 + 口播/正文 + 话题,守小红书红线 |
| 抓取工具 | Apify 官方 IG 抓取 | Apify 上的 `memo23/xiaohongshu-all-in-one-scraper`(免登录,不用你的小红书帐号) |

> 关键词搜到的笔记没有粉丝数,所以没有 Viral Score 和互动率,只看「赞 / 藏 / 评」和 ×倍数。

---

## 第 1 步 · 建一个新的 Supabase 项目

1. supabase.com → **New project**(名字例:`xhs-radar`,Region 选 Singapore,数据库密码自己存好)
2. 左边 **SQL Editor** → New query
3. 把仓库里的 `schema.sql` **整段复制**贴进去 → **Run** → 看到 Success
4. 左边 **Table Editor** → `competitors` 表:已经放好你 12-09 研究过的 8 个小红书账号 + 4 个关键词,`active` 都打勾了

> 免费方案可以有 2 个项目:IG 雷达一个,这个一个。

## 第 2 步 · 复制 3 把 Supabase 钥匙

新项目的 **Settings → API Keys**:Project URL、**Publishable key**(`sb_publishable_` 开头)、**Secret key**(`sb_secret_` 开头,私密)。

## 第 3 步 · 在这个仓库填钥匙

仓库 → **Settings → Secrets and variables → Actions → Secrets** → New repository secret:

| Secret 名字 | 值 |
|---|---|
| `SUPABASE_URL` | 第 2 步的 Project URL |
| `SUPABASE_ANON_KEY` | 第 2 步的 **publishable key** |
| `SUPABASE_SERVICE_ROLE_KEY` | 第 2 步的 **secret key** |
| `APIFY_TOKEN` | **跟 IG 雷达用同一个**:Apify → Settings → API & Integrations |
| `GEMINI_API_KEY` | **跟 IG 雷达用同一个**(aistudio.google.com → Get API key) |

再到 **Variables** 分页加:`BRAND` = `小红书爆款雷达`,`SYNC_DAY` = `每月1、11、21号`。

## 第 4 步 · 开网页

✅ 已经开好了(main 分支的 /docs)。以后想检查:仓库 → **Settings → Pages**。

## 第 5 步 · 首次运行

仓库 → **Actions** → 左边 **Sync Content** → **Run workflow**。之后自动接力:转录 → AI 拆解 → 我的稿 → 生成网页,大约 20–60 分钟。

网址:**https://cindyngproperties.github.io/my-xhs-radar/**

---

## 💰 费用(Apify)

| | 每次 |
|---|---|
| 每个竞对账号:主页 + 最新 15 条笔记 | 约 US$0.07 |
| 每个关键词:每次两次搜索 × 10 条笔记 | 约 US$0.07 |
| **现在:5 个关键词,账号暂停** | **约 US$0.35 / 次,每月 3 次 ≈ US$1.05 / 月** |

Apify 免费方案每月有 US$5 额度,**跟 IG 雷达共用**(IG 每周一约 US$0.60,约 US$2.4–3.0 / 月),加起来约 US$3.45–4.05。预算锁 `MAX_RUN_COST` 保证一次同步不超过 US$0.35。每次运行的日志第一段会写这次最多花多少。

⚠️ 这个抓取工具在**免费方案每次最多给 20 条笔记**,所以系统是一个账号/关键词跑一次。`NOTES_PER_ACCOUNT`、`KW_RESULTS` 不要调超过 20,除非你升级 Apify 付费方案。

## 加 / 停账号和关键词

Supabase → Table Editor → `competitors`:

- **加竞对账号**:username 贴小红书**主页**链接(`xiaohongshu.com/user/profile/…`,不要贴笔记链接),tracker 填 `XHS`,active 打勾
- **加关键词**:username 写关键词,tracker 填 `KW`,active 打勾
- **停**:取消 active,不用删行(网页也会藏起它的笔记)
- 🤖 系统每次会把关键词结果里常出现的账号加进来当**推荐**(active 没勾,notes 写「系统推荐」),觉得好就勾上

每多一个账号约 +US$0.07 / 次,每多一个关键词约 +US$0.05 / 次。

## 调整(不用改代码)

仓库 → Settings → Secrets and variables → Actions → **Variables**:

| Variable | 默认 | 作用 |
|---|---|---|
| `NOTES_PER_ACCOUNT` | `15` | 每个账号抓几条最新笔记(最多 20,**会加钱**) |
| `KW_RESULTS` | `10` | 每个关键词抓几条(最多 20,**会加钱**) |
| `KW_SORT` | `mostLiked` | 关键词怎么排:`mostLiked` / `mostSaved` / `mostCommented` / `latest` / `general` |
| `KW_TIME` | `halfYear` | 关键词搜多久以内:`week` / `halfYear` / `all` |
| `KW_KEEP` | `10` | 每个关键词留几条进网页 |
| `DAYS_BACK` | `120` | 竞对账号只看多少天内的笔记 |
| `MIN_ER` / `MIN_COMMENTS` / `OUTLIER_X` | `0.02` / `10` / `1.5` | 竞对笔记的入选门槛(满足任一条) |
| `MIN_ENGAGE` | `10` | 赞+藏+评低于这个的直接丢 |

| `KW_FRESH_RESULTS` | `10` | 每个关键词第二次搜索:这一周新发的笔记(按点赞)。`0` = 关掉 |
| `KW_FRESH_TIME` | `week` | 第二次搜索的时间范围:`week` / `day` |
| `MAX_RUN_COST` | `0.35` | 预算锁(美元):一次同步最多花多少。超过就先跳过「这一周」的搜索,从最后一个关键词开始 |

> 每月 1、11、21 号同步(大约每 10 天,IG 雷达 + 小红书雷达合计控制在每月 US$4 以内)。
> 每个关键词每次搜两次:半年内最多赞(抓正在冒起来的爆款)+ 这一周新发的。
> 网页一打开就是「本轮 Top 10」:这一轮第一次抓到的笔记里,超出同组中位数最多的 10 条。
> 发布 10 天内就被抓到的新笔记只跟其他新笔记比,不会被半年的大爆款压下去。

## 卡住了

| 现象 | 怎么办 |
|---|---|
| 网页 404 | 等首跑完整结束;再看 Actions 有没有红色失败 |
| 抓到 0 条 | Actions → Sync Content 日志里**逐个来源的表格**:`抓到` 是 0 = 链接贴错或 active 没勾;某行写 failed = 那次抓取失败,下次会再试 |
| 某个账号一直失败 | 抓取工具可能被小红书挡了,或账号改了设置。先停掉那个账号(取消 active) |
| AI 拆解 / 我的稿 空的 | Secrets 里没有 `GEMINI_API_KEY`,或免费额度当天用完(隔天自动补) |

## 三条红线

1. **secret key**(`sb_secret_` 开头)只进 Secrets,不要贴到别处
2. 仓库是 Public:竞对笔记、AI 拆解、我的稿,任何人拿到链接都看得到
3. `schema.sql` 里的「安全锁」那段不要删
