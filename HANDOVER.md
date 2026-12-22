# 店主交接与长期部署

老师使用店主身份，另一位管理员保留同等业务权限。两人都能修改五档月价、暂停新订单、查看订单、读取工单和图片、跟进与回复售后。邮箱和凭证属于买家资料，只给确实需要处理业务的人登录。

**同一家店要连接同一个服务实例。** 各自解压启动会得到两套口令、价格和数据。GitHub Pages 仅展示买家页面。店主身份也不会自动转移 GitHub 仓库、域名、云服务器或支付商户的所有权。

## 第一次打开

- 本机演示按 [README](README.md) 安装依赖，再运行 `run.cmd`。打开 [工作台](http://127.0.0.1:8766/)，在本机运行 `access.cmd`，按 1 查看店主口令，按 2 查看管理员口令。选择后用记事本读取，只复制一行口令，不要编辑文件。
- 正式服务请由老师在自己的服务器上首次启动。程序在服务器的 `private/` 下单独生成两份随机口令。老师保管 `teacher.key`，通过私密渠道把 `merchant.key` 交给另一位管理员。只需输入自己的那一份，重启时继续有效。公开代码和交接 ZIP 不包含口令。
- 一次登录 60 分钟。退出、服务重启或更换个人口令后需重新登录。关闭当前页会丢失页面中的登录信息。两人的未读记录会随数据库保存。

## 日常处理

1. 在「套餐定价」保存人民币月价。留空即不展示价格。只有 Plus 可以在商城选择。右侧显示商城已保存的价格和开通条件。遇到别人刚改过价的提示，先确认自己的修改，再点「重新载入」核对新价格。
2. 订单一创建就有提醒，确认收款和转入人工核对时会再次提醒。同一订单只保留最新一条。收到「新订单」时，先核实订单状态。待支付订单没有入账。遇到「待核对」请按 [接入指南](CONNECT.md) 对账，避免重复采购。
3. 进入「售后工单」能查看问题、邮箱和图片。先点「跟进处理」，核对信息后再回复或办结。未接 SMTP 可以用本机邮件客户端回复。打开详情只把消息标为个人已读，不会替另一人办结问题。
4. 正常联网且页面运行时每 5 秒检查新消息。红色角标、顶部横幅和标签标题显示未读，点击横幅只看未读，取消勾选即可回到全部。批量已读包含其他筛选条件及分页内的旧消息，保留操作之后到达的提醒。升级旧库时，历史订单和工单首次作为未读列出，核对后可批量标记。
5. 「提醒设置」里可选声音和桌面通知，每次登录默认关闭。桌面通知需要浏览器允许，切到其他标签时才会显示，只含消息类别。页面关闭、登录失效或设备休眠时无法保证提醒。可参考 [MDN 浏览器通知说明](https://developer.mozilla.org/en-US/docs/Web/API/Notifications_API/Using_the_Notifications_API)。

## 双域名部署示例

以下以 Linux、systemd、Python 3.12 和同机 Caddy 2 为例。两台浏览器分别使用各自口令。服务商、商户、销售范围与售后邮箱由店主按 [CONNECT.md](CONNECT.md) 核验接入。初次部署保留关闭交易的配置。

| 访问者 | 入口示例 | 同机服务 |
| --- | --- | --- |
| 买家 | `https://shop.example.org/` | `127.0.0.1:8764` |
| 老师、管理员 | `https://desk.example.org/` | `127.0.0.1:8766` |

### 1. 准备独立运行环境

让两个域名解析到服务器。应用只监听本机，两端口都不要向外开放。使用专用系统账户 `relay`。把交接包内含 `app.py` 的文件夹放到 `/opt/relay-order-desk`，代码由管理员维护，只有数据目录由运行账户写入。不要覆盖已有数据库或密钥。下面命令适用于空白服务器，已有账户时跳过创建步骤。

```sh
sudo useradd --system --user-group --home-dir /opt/relay-order-desk --shell /usr/sbin/nologin relay
cd /opt/relay-order-desk
sudo install -d -o relay -g relay -m 700 private
sudo python3.12 -m venv .venv
sudo .venv/bin/python -m pip install -r requirements.txt
sudo -u relay .venv/bin/python -B -m unittest -q
sudo install -m 600 deploy/relay.env.example /etc/relay-order-desk.env
sudoedit /etc/relay-order-desk.env
```

将 `PUBLIC_ORIGIN` 和 `ADMIN_ORIGIN` 改成实际的两个 HTTPS 来源，使用小写域名，不带路径、端口或尾斜杠。填写 `RELAY_CONTACT`。服务器上环境配置由 systemd 注入。请把商户凭据保存在仓库外，确保仅服务账户和服务器管理员可读，避免放在 `/home` 下。支付与供货联调完成前保持 `RELAY_OPEN=0` 和 `RELAY_AUTHORIZED=0`。

### 2. 启动并配置反向代理

```sh
sudo install -m 644 deploy/relay-order-desk.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now relay-order-desk
sudo systemctl status relay-order-desk
```

将 [Caddyfile](deploy/Caddyfile) 中的两个站点合并进服务器已有的 Caddy 配置，替换域名，保留其他网站配置。模板假定 Caddy 直接接收客户端连接。后台默认只允许回环地址。在 `@denied not remote_ip` 后追加老师和管理员实际的固定出口 IP，或受控 VPN 的地址段。不要照抄示例 IP。若前面还有 CDN 或其他代理，请为管理入口单独配置可信来源与身份验证，避免把整个共享代理出口加入允许名单。建议启用带多因素验证的访问网关。

使用 [Caddy 自动 HTTPS](https://caddyserver.com/docs/automatic-https) 时请确认域名、证书签发条件、80 和 443 端口。模板使用 [反向代理](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) 和 [来源地址匹配](https://caddyserver.com/docs/caddyfile/matchers)，不把项目目录当作网站根目录。

```sh
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

已启用 `ADMIN_ORIGIN` 后，请从该域名登录。后台提示 403 时检查访问 IP、浏览器地址和请求 Host、Origin 是否匹配。两个域名都应在根路径访问。修改环境变量后运行 `sudo systemctl restart relay-order-desk`。保持单实例运行。

### 3. 验收并接管

- 从允许的网络打开管理域名，老师和管理员分别登录。使用两台设备或独立浏览器会话。两人应看到同一价格和业务数据。未登录访问 `/manage/alerts` 应返回 401，商城域名访问该接口应返回 404，未放行的管理入口应返回 403。
- 正式开放前用不含个人资料的样例申请售后，检查红色角标、独立已读、跟进、邮箱与图片。单独确认真实 SMTP 发信及退信路径。演练恢复备份，按 [接入指南](CONNECT.md) 逐项完成签约渠道和退款对账。不要用客户的会话、Cookie 或录制的支付请求开通服务。
- 如需让老师独立维护代码，可由老师在自己的仓库导入交接包，保留许可及素材说明。后续更新只替换代码，保留服务器私有数据和环境配置。

## 更换口令与备份

在项目根目录以服务账户执行相应命令。一次只更换一个人。新口令仅写入对应文件，旧登录在下一次请求时失效。换人时也应及时取消旧网络访问权限。

```sh
sudo -u relay .venv/bin/python workbench.py --rotate teacher
sudo -u relay .venv/bin/python workbench.py --rotate merchant
```

Windows 可分别运行 `.venv\Scripts\python.exe workbench.py --rotate teacher` 或 `.venv\Scripts\python.exe workbench.py --rotate merchant`。不要仅删除文件，勿用个人社交或支付口令。

迁移已运营的店铺前先关闭新下单、核对未完成交易并安排维护窗口，停止旧实例，备份完整 `private/` 及服务器独立配置。数据库与 `receipts.key` 必须配套恢复，否则工单、凭证和受保护的交付信息可能无法读取。密钥、口令和备份只通过加密渠道交接。新机核验通过后再开放流量，避免两台实例同时处理相同订单。
