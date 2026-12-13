# SAD Linux 官网

<https://yaxiaiyuting.github.io/sad-linux/>

## 是什么

单文件静态站：`index.html`（629 行，零外部依赖，不引任何 CSS/JS/字体/图标库）。
配色直接取 fastfetch 那套 256 色 —— 羽毛 242 灰、肚皮 37 白、嘴脚 214 橙、字 203 珊瑚红。

```
website/
├── index.html                      整个站点（HTML + CSS 内联）
├── images/
│   └── sad-linux-fastfetch.png     真机截图（README 顶部也用它）
├── package.json                    只是本地预览的便利，没有运行时依赖
├── tools/
│   └── check-html.py               结构 + 资源引用校验
└── README.md                       本文件
```

## 本地预览

```bash
cd website
npm run dev          # → http://127.0.0.1:8080
# 或者不用 npm：
python3 -m http.server 8080 --bind 127.0.0.1
```

## 校验

```bash
cd website
npm run check        # 等价于 python3 tools/check-html.py index.html
```

检查三件事：

1. HTML 标签是否全部闭合、配对
2. 本地 `src=` / `href=` 引用的文件是否存在
3. 输出结论，非 0 退出码表示有问题（CI 里会中断部署）

## 部署

现在有**两个托管**，内容同源：

| 托管 | 地址 | 部署方式 |
|---|---|---|
| **Cloudflare Pages**（主） | <https://sad-linux.pages.dev> | `wrangler pages deploy` 或 CF 后台连 GitHub |
| GitHub Pages（备份） | <https://yaxiaiyuting.github.io/sad-linux/> | `.github/workflows/pages.yml` 自动 |

### Cloudflare Pages（主）

```bash
cd website
wrangler pages deploy . --project-name=sad-linux --branch=master
```

产物地址：`https://<hash>.sad-linux.pages.dev`（预览）+ `https://sad-linux.pages.dev`（生产）。

配置文件：

- `_headers` —— 安全响应头 + 缓存策略
  ```
  /*                 X-Frame-Options: DENY / nosniff / Referrer-Policy / Permissions-Policy
  /*.html            Cache-Control: max-age=0, must-revalidate
  /images/*          Cache-Control: max-age=31536000
  ```
- `_redirects` —— `/docs/index.html` → `/`（301），兼容老链接

两者都已实测生效（`cf-ray` 显示东京节点）。

### GitHub Pages（备份）

`.github/workflows/pages.yml` 在 `website/**` 有改动时自动部署：

```
push 到 master（website/ 有变更）
  → python3 website/tools/check-html.py（失败就中断）
  → 检查有没有 >5MB 的文件
  → 上传 website/ 作为 Pages artifact → deploy-pages
```

**为什么用 Actions 而不是「Deploy from branch」**：Pages 的分支模式只支持仓库根目录
或 `/docs`。官网独立成 `website/` 之后只能用 Actions 部署。

## 绑定自定义域名

前提：域名已经在 Cloudflare 上（NS 已迁过来）。

1. CF 后台 → **Workers & Pages** → `sad-linux` → **Custom domains** → *Set up a custom domain*
2. 填域名，比如 `sad.example.com` 或 `example.com`（裸域也行）
3. CF 会自动：
   - 在 DNS 里建 CNAME 指向 `sad-linux.pages.dev`
   - 签发边缘证书（universal SSL）
4. 建议在 CF → SSL/TLS 把加密模式设为 **Full (strict)**，并开启 *Always Use HTTPS*

DNS 记录形式（如果手动建）：

```
类型    名称              内容                    代理
CNAME   sad               sad-linux.pages.dev     已代理（橙云）
```

裸域也一样用 CNAME（CF 支持 CNAME flattening，不需要 A 记录）。

## 改内容时的注意事项

### 含中文的元素必须用 `--sans`

`--mono`（DejaVu Sans Mono 打头）没有中文字形。某些发行版的 fontconfig 被改过，
写死 `"Noto Sans CJK SC"` 这种家族名反而匹配不到 —— 只有栈尾落到 `sans-serif`
才能回退到真有 CJK 字形的字体。

所以规则是：**含中文的元素一律 `font-family: var(--sans)`**，
`--mono` 只留给纯 ASCII（`code`、企鹅 ASCII、`SAD Linux 1.0`、`0x9000000d`、统计数字）。

### 企鹅 ASCII 不要手写

`index.html` 里那段 `<pre class="penguin">` 是从
[`rootfs/sad-linux/sad-plain.txt`](../rootfs/sad-linux/sad-plain.txt) 生成的。
手写会在编辑器里被吃掉缩进，企鹅就歪了。要改就改源文件，再重新生成。

### 加新截图

丢进 `images/`，在 `index.html` 里用相对路径引用 `images/xxx.png`。
如果也想放进 README，用 `website/images/xxx.png`（相对仓库根）。

## 自定义域名

见仓库根目录的说明，或直接改 `website/CNAME`（内容为纯域名，一行）。

GitHub Pages 侧的设置：Settings → Pages → Custom domain，勾选 Enforce HTTPS。
Cloudflare 侧：CNAME 记录指向 `yaxiaiyuting.github.io`，**代理状态先设为 DNS only**
（灰云），等 GitHub 签发完证书再考虑开橙云。
