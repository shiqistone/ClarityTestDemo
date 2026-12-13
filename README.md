# 视频上传自动化

用 Playwright 驱动网页端，把本地视频批量发到小红书（已完成第一版），TikTok 用官方 API 传到草稿箱（见下方「TikTok」）。

脚本在**你自己的电脑上**运行。登录靠你本人扫码，登录状态只存在本机的 `auth/` 目录里（已在 `.gitignore` 中，不会提交）。脚本不需要也不保存账号密码。

## 安装

需要 Python 3.10 或更新版本。

```bash
python -m venv .venv
source .venv/bin/activate          # Windows 用 .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

## 使用

**1. 登录一次（扫码）**

```bash
python -m uploader login xiaohongshu
```

会弹出浏览器，用小红书 App 扫码登录。登录成功后状态保存到 `auth/xiaohongshu.json`，以后不用再扫，失效时脚本会提示重新登录。

**2. 写发布清单**

把 `examples/posts.example.yaml` 复制成根目录下的 `posts.yaml`，改成你的视频、标题、正文、话题、封面和定时时间。先校验一下：

```bash
python -m uploader check posts.yaml
```

**3. 演练（默认，不会发布）**

```bash
python -m uploader upload xiaohongshu posts.yaml
```

脚本会上传视频，填好所有内容，截图存到 `logs/`，但**不点发布**，留着浏览器让你检查，按回车关闭。

**4. 真正发布**

```bash
python -m uploader upload xiaohongshu posts.yaml --publish
```

## 清单字段

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `video` | 是 | 视频路径，相对于清单文件所在目录 |
| `title` | 是 | 最多 20 字 |
| `description` | 否 | 正文，最多 1000 字 |
| `topics` | 否 | 话题列表，或者用逗号隔开，不用写 `#` |
| `cover` | 否 | 自定义封面图片；不写就用平台默认封面 |
| `schedule_at` | 否 | 定时发布，如 `2026-12-20 20:00`，需在 1 小时后到 14 天内；不写就立即发布 |

文件开头的 `timezone`（默认 `Asia/Shanghai`）决定定时时间按哪个时区理解。

## 多平台分发：一个视频，多个平台

**做什么**：YouTube 照旧用各系列自己的流程上传（万物有歌、One Number Sky 各有脚本和排期，这里不动）。
分发脚本只**读** YouTube 那边的上传记录，发现新视频就自动排进 RedNote 的队列；RedNote 有自己独立的排期。

- 默认 `mode: daily`：RedNote **每天只发一期**（13:00），按 YouTube 的先后顺序，万物有歌和 One Number Sky **轮流**；
  某个系列没存货时用另一个补，不空一天。比 YouTube 落后也没关系。
- 也可以改成 `mode: sync`：和 YouTube 同一时刻发，已公开的旧视频每天补一条。
- RedNote 只能定时到 14 天以内，所以 `dist run` 每次只提交未来 14 天的；隔几天再跑一次，后面的就接上了。
- 万物有歌有横屏完整 MV 和竖屏 Short，两个都发。Short 是给 MV 做宣传的：和 MV **同一天**发（MV 13:00，Short 13:10），
  算同一期，放同一个合集，正文写明「完整版 MV《歌名》在合集里」。One Number Sky 只有竖屏短视频。
- One Number Sky 的中文标题和正文在 `texts/rednote.yaml`，新视频要在这里加一段，否则会标成「待改文案」。
- 两个系列在 RedNote 上放进**各自的合集**，不混在一起（合集要先在 RedNote 里建好，名字一字不差）。
- RedNote 那期不会早于这支视频在 YouTube 公开的时间。
- 以后加 TikTok：在配置里给系列加 `tiktok`、加 `tiktok` 的排期，再写一个 `platforms/tiktok.py`，同一套流程就接上了。

**准备一次**：把 `examples/distribute.example.yaml` 复制成根目录的 `distribute.yaml`，按需要改时间和话题。

**平时只用三条命令**（都在本目录下运行）：

```bash
python -m uploader dist plan              # 看 YouTube 有没有新视频，排进 RedNote，打印排期表
python -m uploader dist run               # 演练：把近 14 天要发的填进 RedNote，不提交
python -m uploader dist run --publish     # 真的交给 RedNote 定时发布（RedNote 到点自己发，电脑可以关）
```

排期和文案都在 `dist_queue.yaml` 里，可以直接改：改 `title`（最多 20 字）、`description`、`topics`；
不想发某条把 `status` 改成 `skip`；标成 `needs_edit` 的是标题太长（比如英文标题），改好后把 `status` 改回 `planned`。

## TikTok：官方 API 传到草稿箱

TikTok 走**官方 Content Posting API**，不开浏览器、不模拟操作。官方规定个人工具不能直接公开发布，
所以脚本把视频传进你 TikTok 的**收件箱 / 草稿**，你在 App 里点开通知，贴上文案，发布或设定时。

**限制（来自官方文档）**：24 小时内最多 5 条待处理；API 不能带文案也不能定时，所以文案由脚本整理进 `tiktok_captions.md`；
视频要 mp4 / mov / webm，不超过 4GB，通常不超过 3 分钟。

**准备一次**

1. 在 TikTok App 注册账号（抖音账号不通用）。
2. 在 developers.tiktok.com 注册开发者账号，Manage apps → Connect an app，平台选 **Desktop**。
   - 官网、服务条款、隐私政策三个网址填 GitHub Pages 上的 `docs/` 页面：
     `https://shiqistone.github.io/ClarityTestDemo/`、`.../terms.html`、`.../privacy.html`，按后台提示验证网址。
   - 添加产品 **Login Kit** 和 **Content Posting API**，权限勾 `user.info.basic`、`video.upload`。
   - Login Kit 的 Redirect URI 填：`http://127.0.0.1:3455/callback/`。
     如果后台只收 https，就填 `https://shiqistone.github.io/ClarityTestDemo/callback/`，授权时用 `python -m uploader tiktok login --paste`，
     授权后页面会显示一段网址，复制回命令行即可。
   - 用 **Sandbox** 模式就行，在 Sandbox 里把你自己的 TikTok 账号加为 Target user，不用提交审核。
3. 把应用的 Client key / Client secret 存到本机 `auth/tiktok_app.json`（不会提交）：
   `{"client_key": "...", "client_secret": "..."}`
4. 授权一次：`python -m uploader tiktok login`，浏览器里登录 TikTok 并点授权。之后一年内自动续期。

**平时使用**

```bash
cp examples/tiktok.example.yaml tiktok.yaml       # 第一次：复制清单再改
python -m uploader tiktok check tiktok.yaml        # 校验
python -m uploader tiktok upload tiktok.yaml       # 演练：列出这次会传哪几条
python -m uploader tiktok upload tiktok.yaml --send  # 真的传进草稿箱
python -m uploader tiktok status                   # 查处理状态
```

传过的会记在 `tiktok_uploads.json`，不会重复传；有 `planned_at` 的按时间先后传。

### 网页方式：填好后你自己点「定时发布」（不进草稿箱）

脚本打开 TikTok Studio，上传视频、填文案、设封面（`cover`）、选定时（`planned_at`），然后**停住**，
最后的 Schedule / 定时发布按钮由你自己点。脚本从不点发布，也没有任何躲检测的处理。

```bash
pip install playwright                               # 用你电脑上的 Edge，不用 playwright install
python -m uploader tiktok web-login                  # 第一次：在打开的窗口里自己登录 TikTok
python -m uploader tiktok web tiktok.yaml --only A1-sunlight   # 先试一条
python -m uploader tiktok web tiktok.yaml            # 逐条处理清单里还没定时的
```

- 定时要在 15 分钟后到 10 天内（TikTok 网页的限制），超出的会先跳过。
- 每条填好后，你在浏览器里点完定时发布，回到命令行输入 `y`，脚本记进 `tiktok_web_done.json`，下次跳过。
- 封面或定时没能自动填上时会提示，手动补上即可。失败会在 `logs/` 留截图。
- 用 Chrome 的话设环境变量 `TIKTOK_BROWSER=chrome`。

## 出问题时

- 失败时会在 `logs/` 留一张截图，并打印找不到的是哪个元素。
- 小红书页面改版后，通常只需要改 `uploader/platforms/xiaohongshu.py` 顶部的 `SEL`（每个元素有几个候选定位）。
- 加 `--slow 500` 可以放慢每一步，方便看清楚卡在哪里。

## 目录结构

```
uploader/
  __main__.py            命令行入口
  config.py              读取和校验发布清单（可离线测试）
  models.py              VideoPost：各平台共用的数据结构
  platforms/
    base.py              登录状态保存/复用、截图等公共逻辑
    xiaohongshu.py       小红书 / RedNote 创作者中心上传流程
  distribute/
    sources.py           读各系列的 YouTube 上传记录（只读）
    planner.py           分发队列和各平台排期（可离线测试）
    cli.py               python -m uploader dist ...
  tiktok/
    api.py               TikTok 官方 API：授权、分片上传、查状态（只用标准库）
    auth.py              本机授权和 token 自动续期
    manifest.py          tiktok.yaml 清单校验
    cli.py               python -m uploader tiktok ...
docs/                    GitHub Pages：TikTok 开发者应用要验证的官网、服务条款、隐私政策
examples/tiktok.example.yaml
examples/posts.example.yaml
examples/distribute.example.yaml
tests/                   清单校验的单元测试（pytest）
```

## 已知限制

- 页面定位参考公开教程和页面文案编写，尚未在真实账号上跑过，第一次使用时可能需要微调 `SEL`。
- 一次运行里的多条视频是按顺序一条条发布的。平台对频繁发布可能有风控，建议每次不要太多。
- 自动化操作可能不符合平台规则，请自行评估账号风险。
