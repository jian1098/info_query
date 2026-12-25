# info_query
自用数据查询推送仓库，定时查询各类余额/信息并推送通知。

## 架构

- 每个查询任务一个 Python 脚本（如 `query_gas_balance.py`），通过 GitHub Actions 定时触发；
- 所有脚本统一从环境变量读取凭据（对应 GitHub Secrets），不硬编码任何密钥；
- 查询结果通过通知渠道推送，脚本同时把结论写入 `$GITHUB_STEP_SUMMARY`。

## 通知推送

当前支持 **飞书机器人**（interactive card）和 **QQ 邮箱邮件**（SMTP SSL 465 端口发纯文本，`MAIL_TO` 支持逗号/分号分隔多个收件人）：脚本读取 `FEISHU_WEBHOOK` / `MAIL_FROM` / `MAIL_AUTH_CODE` / `MAIL_TO` 环境变量推送，查询失败时飞书卡片标红。

将来会扩展更多通知渠道（如企业微信、PushPlus 等），届时统一在脚本中按配置推送多个渠道。

## 任务

### e城e家燃气余额

- 脚本：`query_gas_balance.py`
- Workflow：`.github/workflows/gas_balance.yml`，每天北京时间 10:00 执行一次（cron `0 2 * * *` UTC）
- 查询流程：
  1. POST `https://wechatapp.ecej.com/livingpay/v3/xcx/getBingCardListV5.json` 获取绑定卡片列表（form-data 参数：`token` / `appKey` / `clientType=wxxcx`；`appKey` 疑似登录时下发的固定值，默认用抓包值，可用 Secret `ECEJ_APP_KEY` 覆盖），从中动态取 `cityId` / `companyCode` / `businessType` / `contractNo` / `paymentNo` / `meterType`；
  2. POST `https://wechatapp.ecej.com/cfgcenter/familyDevice/queryGasMeter` 查询燃气余额，推送燃气余额、燃气表阀门状态、电池电量 3 项。
- 余额接口 body 中 `terminalType` / `eAppKey` / `sign` 暂时写死（`sign` 算法未知，若接口报签名错误需重新抓包）；燃气余额低于 20 时飞书卡片变黄色并提醒前往「e城e家生活馆」小程序充值。

所需 GitHub Secrets：

- `ECEJ_TOKEN`：e城e家小程序 token（请求头 `token` 字段）
- `ECEJ_APP_KEY`：卡列表接口的 appKey（可选；不配置则用代码内置的抓包值，appKey 失效时从小程序重新抓包后配置此项）
- `FEISHU_WEBHOOK`：飞书自定义机器人 webhook 地址
- `MAIL_FROM`：发件邮箱（QQ 邮箱，如 `xxx@qq.com`；若 QQ SMTP 拒绝 GitHub 海外 IP 可改用其他 SMTP 服务，配合 `MAIL_SMTP_HOST`）
- `MAIL_AUTH_CODE`：邮箱 SMTP 授权码（QQ 邮箱在「设置 → 账户 → POP3/SMTP 服务」开启后获取）
- `MAIL_SMTP_HOST`：SMTP 服务器地址（可选，默认 `smtp.qq.com`；QQ 邮箱封 GitHub 海外 IP 时可换 SendCloud：`smtp.sendcloud.net`，实测 587/STARTTLS 可用，465/SSL 会被断开）
- `MAIL_SMTP_USER`：SMTP 登录用户名（可选，默认同 `MAIL_FROM`；SendCloud 填 API_USER，与发件地址不同）
- `MAIL_TO`：收件邮箱，多个用逗号分隔（可与其他任务共用）
