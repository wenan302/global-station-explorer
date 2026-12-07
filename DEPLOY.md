# 部署到 GitHub Pages

> 目标：把本仓库发布为 `https://<username>.github.io/<repo>/`，
> 并保证页面能通过 `d3.json('./data/...')` 正确加载 18.9 MB 数据。

---

## 零、先自查三个最容易翻车的点

| 检查项 | 怎么查 | 为什么重要 |
|---|---|---|
| 路径必须是相对路径 | 全仓搜 `fetch('/` `d3.json('/` `src="/` | 绝对路径 `/data/...` 在 Pages 上会指向域名根目录 → 404 |
| 文件名大小写一致 | 仓库里是 `snow_data.geojson`，引用处也必须是它 | Linux 区分大小写，`Snow_Data.geojson` → 404 |
| `index.html` 在仓库根目录 | Pages 源选 `main` / `(root)` 时，根目录的 `index.html` 才是入口 | 放在子目录会 404 |

> 本仓库已满足：全部引用形如 `./data/snow_data.geojson`，文件名全小写，
> `index.html` 与 `data/` 均在根目录，且已放 `.nojekyll`。

---

## 一、准备本地仓库

```bash
cd D:/GISmap/text02

git init
git add .
git commit -m "feat: 全球站点积雪深度/降水量时空演变交互图集"
```

> `.gitignore` 已排除 `.venv/`、原始 shp 目录、`handoff/`、`deliverable/` 等，
> 所以 `git add .` 只会加入约 19 MB 的站点数据与页面本身。

检查一下将要提交的内容：

```bash
git status --short
git ls-files | wc -l
```

---

## 二、在 GitHub 上建空仓库

1. 打开 <https://github.com/new>
2. **Repository name**：建议 `global-station-snowfall-explorer`
   （GitHub Pages 地址 = `https://<username>.github.io/<repo>/`）
3. **Public**（作业要求开源；私有仓库无法开 Pages）
4. ⚠️ **不要**勾选 "Add a README file" / `.gitignore` / License —— 本地已有，会冲突
5. 点 **Create repository**

---

## 三、推上去

```bash
cd D:/GISmap/text02
git remote add origin https://github.com/<username>/<repo>.git
git branch -M main
git push -u origin main
```

> 若提示认证：GitHub 已不支持密码推送，改用 **Personal Access Token**
> （<https://github.com/settings/tokens> → Generate new token → 勾选 `repo`），
> 或先在浏览器登录 GitHub 后由 Git Credential Manager 弹窗授权。

---

## 四、开启 Pages

1. 进入仓库 → **Settings** → 左侧 **Pages**
2. **Source** 选 **Deploy from a branch**
3. **Branch** 选 `main`，**Folder** 选 **`/ (root)`**
4. 点 **Save**
5. 等 1–2 分钟，页面顶部出现绿色横幅 **"Your site is live at …"**

---

## 五、验收（必做，别跳）

用**无痕窗口**打开 `https://<username>.github.io/<repo>/`，逐项确认：

| # | 检查 | 期望 |
|---|---|---|
| 1 | 页面能加载 | 出现深色地图 + 站点点，不是白屏 |
| 2 | `F12 → Network` | `snow_data.geojson` / `precip_data.geojson` 状态 **200**，无 404 |
| 3 | `F12 → Console` | **无红色报错** |
| 4 | 点击一个站点 | 右下角弹出百年双轴曲线 |
| 5 | Shift 拖一个框 | 面板变为「区域汇总」 |
| 6 | 切到热力 / 3D 柱 | 正常渲染，无错位 |
| 7 | 模拟 390×844 | 面板不遮挡地图主体 |

> 首屏要下 18.9 MB，慢一点是正常的。**务必用无痕窗口**测试，
> 否则浏览器缓存会让你误以为部署成功。

---

## 六、常见问题

| 现象 | 原因 | 解法 |
|---|---|---|
| 页面 404 | Pages 源不是 `main` / `(root)` | 回 Settings → Pages 重选 |
| 地图空白，Console 报 `Failed to fetch` | 用了绝对路径 | 改成 `./data/...` |
| 数据 404 但页面正常 | 文件名大小写不一致 | Linux 区分大小写，逐字核对 |
| 样式全丢 / 排版错乱 | Jekyll 处理了带下划线的目录 | 确认仓库根目录有 `.nojekyll`（本仓库已放） |
| 提交后没生效 | 部署还在跑 | 等 1–2 分钟，或看 Actions 页面的 `deployments` 任务 |
| 想重新部署 | 改了文件 | 推一次 commit 即可自动触发 |

---

## 七、部署完成后

按作业要求到 <https://github.com/Jianghao/ucasmap/issues> 提交 Issue：

- **标题格式**：`2026-学号-姓名-作品主题`
- **正文**：按官方模板填写 —— 作品链接、简介与科学问题、2–3 张截图、
  Vibe Mapping 实践日志摘要、10 项自查勾选表
- 模板原文见 [docs/课程作业要求.md](docs/课程作业要求.md)
