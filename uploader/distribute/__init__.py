"""一个视频，多个平台：分发编排层。

思路（详见 README「多平台分发」）：
- YouTube 仍然走各系列自己的上传流程（万物有歌、One Number Sky 各有脚本和排期）。
- 这里只「读」YouTube 那边的上传记录，发现新视频就排进其他平台（目前是 RedNote）的队列。
- 每个平台有自己的排期规则，互不影响：RedNote 每天一期、两个系列轮流。
- 以后加 TikTok：在配置里给系列加上 tiktok、写好 tiktok 的排期，再加一个 platforms/tiktok.py。
"""
