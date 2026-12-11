-- ============================================================
-- 小红书爆款雷达 · Supabase 建表
--
-- ✅ 可以安全重复跑:不会删任何数据。
-- 在 Supabase → SQL Editor 整段粘贴 → Run,看到 Success 即可。
-- 这是一个【新的】Supabase 项目,跟 IG 雷达分开。
-- ============================================================

-- ---------- 爆款笔记 ----------
create table if not exists posts (
  id              bigint generated always as identity primary key,
  post_id         text unique not null,               -- 小红书笔记 ID
  tracker         text not null default 'XHS',        -- XHS = 竞对账号 / KW = 关键词
  source          text,                               -- 哪个竞对账号(用户 ID)或哪个关键词抓到的
  competitor      text,                               -- 发这条笔记的账号昵称
  author_id       text,                               -- 发这条笔记的账号 ID(用来开主页)
  caption         text,                               -- 标题 + 正文
  transcript      text,                               -- 视频口播稿(自动转录)
  ai_breakdown    text,                               -- AI 拆解(自动生成)
  my_script       text,                               -- 我的版本(AI 按 brand_voice.md 改写)
  post_type       text,                               -- 视频 / 图文
  likes           integer default 0,
  saves           integer default 0,                  -- 收藏
  comments        integer default 0,
  shares          integer default 0,
  followers       integer default 0,                  -- 关键词结果没有粉丝数,是 0
  engagement      integer generated always as
      (greatest(likes, 0) + greatest(saves, 0) + greatest(comments, 0)) stored,
  engagement_rate numeric generated always as
      ((greatest(likes, 0) + greatest(saves, 0) + comments)::numeric / nullif(followers, 0)) stored,
  viral_score     numeric generated always as
      (round((greatest(likes, 0) + greatest(saves, 0) * 2 + comments * 3)::numeric
             / nullif(followers, 0) * 100, 2)) stored,
  post_date       date,
  post_url        text,
  thumbnail_url   text,                               -- 封面(链接不会过期)
  video_url       text,                               -- 视频(链接几天后过期,同步后马上转录)
  hashtags        text,
  is_video        boolean default false,
  status          text default '未处理',               -- 未处理/拍摄中/已处理/跳过
  last_synced     date,
  created_at      timestamptz default now()
);

-- ---------- 追踪名单(自助管理:加行 = 追踪,取消 active = 停) ----------
-- tracker = 'XHS':username 填竞对的小红书主页链接
-- tracker = 'KW' :username 填搜索关键词
create table if not exists competitors (
  id         bigint generated always as identity primary key,
  username   text not null,
  tracker    text not null default 'XHS',
  active     boolean default true,
  notes      text,
  created_at timestamptz default now()
);

-- 去掉重复(重复 = 同一个账号抓两次 = Apify 双倍花钱)
delete from competitors a
 using competitors b
 where a.id > b.id
   and lower(btrim(a.username)) = lower(btrim(b.username))
   and a.tracker = b.tracker;

create unique index if not exists competitors_username_uniq
    on competitors (lower(btrim(username)), tracker);

-- status 白名单:公开 key 能改这一列,不锁死的话任何人可以往里塞任意长文本
update posts set status = '未处理'
 where status is null or status not in ('未处理', '拍摄中', '已处理', '跳过');

alter table posts drop constraint if exists posts_status_chk;
alter table posts add  constraint posts_status_chk
      check (status in ('未处理', '拍摄中', '已处理', '跳过'));

create index if not exists posts_status_idx  on posts (status);
create index if not exists posts_score_idx   on posts (viral_score desc nulls last);
create index if not exists posts_source_idx  on posts (source);
create index if not exists posts_synced_idx  on posts (last_synced);

-- ============================================================
-- 安全锁(关键!不要删):浏览器的公开 key 只能【读笔记】+【改 status 一列】。
-- ============================================================
alter table posts       enable row level security;
alter table competitors enable row level security;

revoke all on posts       from anon;
revoke all on competitors from anon;

-- 后台脚本用的 secret key(service_role)要能读写两张表。
-- 新的 Supabase 项目不会自动给权限,所以这里写明。
grant usage on schema public to service_role;
grant all on posts, competitors to service_role;
grant usage, select on all sequences in schema public to service_role;

grant usage on schema public to anon;
grant select on posts to anon;
grant update (status) on posts to anon;

drop policy if exists "anon read posts"    on posts;
drop policy if exists "anon update status" on posts;
create policy "anon read posts"    on posts for select to anon using (true);
create policy "anon update status" on posts for update to anon using (true) with check (true);

-- ============================================================
-- ↓↓↓ 追踪名单:来自 reference/competitors.md(2026-12-09 小红书那一轮) ↓↓↓
--   竞对账号:贴小红书【主页】链接(不要贴笔记链接)
--   关键词:  直接写词
--   想加就复制一行改掉;重复跑不会产生重复
-- ============================================================
insert into competitors (username, tracker, active, notes) values
  ('https://www.xiaohongshu.com/user/profile/677e1cb0000000000801957d', 'XHS', true, 'DpcHomes Jessie的房视界'),
  ('https://www.xiaohongshu.com/user/profile/5fc23bb3000000000101e3c9', 'XHS', true, '月亮🌙吉隆坡房产🏡'),
  ('https://www.xiaohongshu.com/user/profile/605f7a2d00000000010048ba', 'XHS', true, '吉隆坡房地产 阿翔'),
  ('https://www.xiaohongshu.com/user/profile/5cb808cd0000000011008443', 'XHS', true, '我的中文名字叫仲纹｜吉隆坡房产'),
  ('https://www.xiaohongshu.com/user/profile/5d9105f3000000000100423b', 'XHS', true, '吉隆坡小彭房产'),
  ('https://www.xiaohongshu.com/user/profile/610a45290000000001000fd8', 'XHS', true, '吉隆坡Joyce千万房产碎碎念'),
  ('https://www.xiaohongshu.com/user/profile/58c343e86a6a696cce0c8545', 'XHS', true, '小花🌸妈妈陪读马来西亚(跨界参考)'),
  ('https://www.xiaohongshu.com/user/profile/61f4808c00000000020190e7', 'XHS', true, 'Lucy妈妈在马来西亚陪读(跨界参考)'),
  ('满家乐',       'KW', true, '关键词'),
  ('马来西亚陪读', 'KW', true, '关键词'),
  ('吉隆坡买房',   'KW', true, '关键词'),
  ('吉隆坡房产',   'KW', true, '关键词')
on conflict do nothing;
