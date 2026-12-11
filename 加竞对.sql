-- 加小红书竞对账号或关键词:改掉下面两行,整段贴到 Supabase → SQL Editor → Run。
-- 竞对账号贴【主页】链接,tracker 填 XHS;关键词直接写词,tracker 填 KW。
-- 重复跑不会产生重复。
insert into competitors (username, tracker, active) values
  ('https://www.xiaohongshu.com/user/profile/换成主页ID', 'XHS', true),
  ('换成关键词', 'KW', true)
on conflict do nothing;
