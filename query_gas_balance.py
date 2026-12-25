#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""查询 e城e家小程序天然气余额，并推送到飞书机器人。

流程：
  1. POST /livingpay/v3/xcx/getBingCardListV5.json 获取绑定卡片列表，
     从中动态取 cityId / companyCode / businessType / contractNo /
     paymentNo / meterType 等参数；
  2. POST /cfgcenter/familyDevice/queryGasMeter 查询燃气余额；
  3. 推送飞书机器人（燃气余额 / 燃气表阀门状态 / 电池电量）。

用法（GitHub Actions 环境变量）：
  ECEJ_TOKEN        e城e家 token（必填，来自 GitHub Secrets）
  FEISHU_WEBHOOK    飞书自定义机器人 webhook（必填，来自 GitHub Secrets）
  ECEJ_RESULT_FILE  可选，结果 Markdown 写入此文件供 step summary 展示
"""

import json
import os
import re
import secrets
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.request
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr

BASE_URL = "https://wechatapp.ecej.com"
CARD_LIST_URL = BASE_URL + "/livingpay/v3/xcx/getBingCardListV5.json"
GAS_METER_URL = BASE_URL + "/cfgcenter/familyDevice/queryGasMeter"
MAX_RETRY = 3

# 卡列表接口未提供、余额接口需要的参数，暂时写死
FIXED_TERMINAL_TYPE = 201
FIXED_E_APP_KEY = "Tn535XYcTn535XYc"
# 签名算法未知，先沿用抓包值；若接口开始报签名错误需重新抓包更新
FIXED_SIGN = "CDCA093F0542D7A766F606D96600797A"
CLIENT_TYPE = "wxxcx"
# appKey 疑似登录时下发、与 token 绑定的固定值，先沿用抓包值；
# 可用环境变量 ECEJ_APP_KEY 覆盖（放入 GitHub Secrets）
DEFAULT_APP_KEY = "20261225144249e793ad6b7ff4f924c6ee48d49f19b38d"

UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X)"


def log(msg):
    print("[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


def post(url, token, body, content_type="application/json"):
    """POST 请求，返回解析后的 payload；网络/5xx 自动重试。"""
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": content_type,
            "token": token,
            "User-Agent": UA,
        },
    )
    attempt = 0
    while True:
        attempt += 1
        try:
            with urllib.request.urlopen(req, timeout=15,
                                        context=ssl.create_default_context()) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if e.code >= 500 and attempt < MAX_RETRY:
                log("HTTP %s，退避后重试（%d/%d）" % (e.code, attempt, MAX_RETRY))
                time.sleep(2.0 * attempt)
                continue
            raise RuntimeError("HTTP %s" % e.code)
        except Exception as e:
            if attempt < MAX_RETRY:
                log("请求异常，退避后重试（%d/%d）：%s: %s"
                    % (attempt, MAX_RETRY, type(e).__name__, e))
                time.sleep(2.0 * attempt)
                continue
            raise RuntimeError("重试 %d 次后仍异常：%s: %s" % (MAX_RETRY, type(e).__name__, e))


def multipart_body(fields):
    """构造 multipart/form-data body，返回 (body_bytes, content_type)。"""
    boundary = "----infoquery" + secrets.token_hex(12)
    parts = []
    for name, value in fields:
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                      % (boundary, name, value)).encode("utf-8"))
    parts.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(parts), "multipart/form-data; boundary=%s" % boundary


def fetch_card_list(token):
    """获取绑定卡片列表（form-data：token / appKey / clientType），返回第一张卡片 dict。"""
    app_key = os.environ.get("ECEJ_APP_KEY") or DEFAULT_APP_KEY
    body, content_type = multipart_body([
        ("token", token),
        ("appKey", app_key),
        ("clientType", CLIENT_TYPE),
    ])
    payload = post(CARD_LIST_URL, token, body, content_type)
    log("卡列表响应：%s" % json.dumps(payload, ensure_ascii=False))
    if payload.get("resultCode") != 200:
        raise RuntimeError("卡列表接口返回 resultCode=%s message=%s" % (
            payload.get("resultCode"), payload.get("message") or "未知错误"))
    data = payload.get("data")
    if isinstance(data, dict):
        cards = data.get("data") or data.get("list") or data.get("records") or []
    elif isinstance(data, list):
        cards = data
    else:
        cards = []
    if not cards:
        raise RuntimeError("卡列表为空，未绑定任何卡片")
    card = cards[0]
    log("使用卡片：contractNo=%s paymentNo=%s cardType=%s"
        % (card.get("contractNo"), card.get("paymentNo"), card.get("cardType")))
    return card


def query_gas_balance(token, card):
    """用卡片信息构造 body 查询燃气余额，返回 data dict。"""
    body = {
        "terminalType": FIXED_TERMINAL_TYPE,
        "cityId": card.get("cityId"),
        "eAppKey": FIXED_E_APP_KEY,
        "companyCode": card.get("companyCode"),
        "businessType": card.get("businessType"),
        "contractNo": card.get("contractNo"),
        "paymentNumber": card.get("paymentNo"),
        "meterType": card.get("meterType"),
        "sign": FIXED_SIGN,
        "timestamp": int(time.time() * 1000),
    }
    log("余额查询 body：%s" % json.dumps(body, ensure_ascii=False))
    payload = post(GAS_METER_URL, token,
                   json.dumps(body, ensure_ascii=False).encode("utf-8"))
    log("余额接口响应：%s" % json.dumps(payload, ensure_ascii=False))
    if payload.get("resultCode") != 200:
        raise RuntimeError("余额接口返回 resultCode=%s message=%s" % (
            payload.get("resultCode"), payload.get("message") or "未知错误"))
    return payload.get("data") or {}


LOW_BALANCE_THRESHOLD = 20
LOW_BALANCE_TIP = "\n\n⚠️ 燃气余额不足，请前往「e城e家生活馆」小程序充值"


def push_feishu(webhook, sections, template):
    """推送到飞书自定义机器人，返回 (ok, reason)。template: green/yellow/red。"""
    color = template
    lines = []
    for name, line in sections:
        if lines:
            lines.append("")
        lines += ["**%s**" % name, line]
    payload = {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": color,
                "title": {"tag": "plain_text",
                          "content": "e城e家燃气余额查询 · %s"
                                     % {"green": "成功", "yellow": "余额不足",
                                        "red": "失败"}.get(template, template)},
            },
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}}],
        },
    }
    data = json.dumps(payload).encode("utf-8")
    attempt = 0
    while True:
        attempt += 1
        try:
            req = urllib.request.Request(webhook, data=data, method="POST",
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15,
                                        context=ssl.create_default_context()) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
                log("飞书响应：%s" % json.dumps(body, ensure_ascii=False))
                if body.get("code") == 0:
                    return True, ""
                return False, ("飞书返回码 %s（19001 多为地址不对；机器人若开了签名校验也会失败。"
                               "检查 Secret FEISHU_WEBHOOK）" % body.get("code", "未知"))
        except urllib.error.HTTPError as e:
            if e.code >= 500 and attempt < MAX_RETRY:
                log("飞书 HTTP %s，退避后重试（%d/%d）" % (e.code, attempt, MAX_RETRY))
                time.sleep(2.0 * attempt)
                continue
            if e.code >= 500:
                return False, "重试 %d 次后仍 HTTP %s" % (MAX_RETRY, e.code)
            return False, "HTTP %s" % e.code
        except Exception as e:
            if attempt < MAX_RETRY:
                log("飞书请求异常，退避后重试（%d/%d）：%s: %s"
                    % (attempt, MAX_RETRY, type(e).__name__, e))
                time.sleep(2.0 * attempt)
                continue
            return False, "重试 %d 次后仍异常：%s: %s" % (MAX_RETRY, type(e).__name__, e)


# ---------------------------------------------------------------- 邮件（QQ SMTP）

# 默认 QQ 邮箱；可用 MAIL_SMTP_HOST 环境变量换其他 SMTP 服务
def _smtp_host():
    host = (os.environ.get("MAIL_SMTP_HOST") or "smtp.qq.com").strip()
    # 容忍 "host:port"、结尾斜杠、多余空白等写法
    host = re.split(r"[:/]", host.strip())[0].strip()
    return host or "smtp.qq.com"


SMTP_HOST = _smtp_host()
# 587 STARTTLS 优先（SendCloud 实测 465/SSL 会断连），失败回退 465 SSL
SMTP_PORTS = [(587, "starttls"), (465, "ssl")]


def _smtp_login_send(smtp_user, auth_code, mail_from, recipients, msg_string,
                     port, mode):
    if mode == "ssl":
        smtp = smtplib.SMTP_SSL(SMTP_HOST, port, timeout=15)
    else:
        smtp = smtplib.SMTP(SMTP_HOST, port, timeout=15)
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
    try:
        smtp.login(smtp_user, auth_code)
        smtp.sendmail(mail_from, recipients, msg_string)
    finally:
        try:
            smtp.quit()
        except Exception:
            pass


def send_email(mail_from, smtp_user, auth_code, mail_to, subject, text):
    """通过 SMTP 发纯文本邮件，返回 (ok, reason)。

    mail_from  : 邮件 From 头（发件人地址）
    smtp_user  : SMTP 登录用户名（QQ 邮箱即邮箱地址；SendCloud 为 API_USER）
    """
    recipients = [a.strip() for a in mail_to.replace(";", ",").split(",") if a.strip()]
    if not recipients:
        return False, "MAIL_TO 为空"
    msg = MIMEText(text, "plain", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr(("info_query", mail_from))
    msg["To"] = ", ".join(recipients)
    msg_string = msg.as_string()
    log("使用 SMTP：%s（登录用户：%s）" % (SMTP_HOST, smtp_user))
    errors = []
    for port, mode in SMTP_PORTS:
        try:
            _smtp_login_send(smtp_user, auth_code, mail_from, recipients,
                             msg_string, port, mode)
            log("邮件已发送至：%s（%s:%d %s）" % (", ".join(recipients), SMTP_HOST, port, mode))
            return True, ""
        except Exception as e:
            errors.append("%d/%s: %s: %s" % (port, mode, type(e).__name__, e))
            log("SMTP %d/%s 失败：%s: %s" % (port, mode, type(e).__name__, e))
    return False, "；".join(errors)


def main():
    token = os.environ.get("ECEJ_TOKEN")
    webhook = os.environ.get("FEISHU_WEBHOOK")

    if not token:
        log("缺少环境变量 ECEJ_TOKEN")
        return 2
    if not webhook:
        log("缺少环境变量 FEISHU_WEBHOOK，本次不推送")

    log("=== 1/2 获取卡片列表 ===")
    ok = False
    low_balance = False
    report = ""
    try:
        card = fetch_card_list(token)
        log("=== 2/2 查询燃气余额 ===")
        data = query_gas_balance(token, card)
        balance = data.get("gasMeterBalance")
        valve = data.get("deviceEnum") or "未知"
        battery = data.get("batteryStatusEnum") or "未知"
        report = ("燃气余额：**%s** m³\n燃气表阀门：%s\n电池电量：%s"
                  % (balance, valve, battery))
        try:
            low_balance = float(balance) < LOW_BALANCE_THRESHOLD
        except (TypeError, ValueError):
            low_balance = False
        if low_balance:
            report += LOW_BALANCE_TIP
        log("结论：%s | %s | %s" % (balance, valve, battery))
        ok = True
    except Exception as e:
        report = "查询失败：%s" % e
        log("结论：%s" % report)

    template = "red" if not ok else ("yellow" if low_balance else "green")
    push_ok, push_reason = None, "未配置（缺少 FEISHU_WEBHOOK，本次不推送）"
    if webhook:
        push_ok, push_reason = push_feishu(webhook, [("e城e家燃气余额", report)],
                                           template)

    # 邮件推送策略：仅每月 1 号或燃气余额 < 20 时发送，其余日期只发飞书
    should_email = time.localtime().tm_mday == 1 or low_balance
    mail_from = os.environ.get("MAIL_FROM")
    mail_auth = os.environ.get("MAIL_AUTH_CODE")
    mail_to = os.environ.get("MAIL_TO")
    mail_smtp_user = os.environ.get("MAIL_SMTP_USER") or mail_from
    mail_ok, mail_reason = None, ""
    if not (mail_from and mail_auth and mail_to):
        mail_reason = "未配置（缺少 MAIL_FROM / MAIL_AUTH_CODE / MAIL_TO）"
    elif not should_email:
        mail_reason = "未推送（非每月1号且余额充足，仅发飞书）"
    else:
        subject = "e城e家燃气余额查询 · %s · %s" % (
            {"green": "成功", "yellow": "余额不足", "red": "失败"}.get(template, template),
            time.strftime("%Y-%m-%d %H:%M"))
        mail_ok, mail_reason = send_email(
            mail_from, mail_smtp_user, mail_auth, mail_to, subject,
            report.replace("**", ""))

    result_json = {
        "query": {"ok": ok, "report": report},
        "push": {"ok": push_ok, "reason": push_reason},
        "mail": {"ok": mail_ok, "reason": mail_reason},
        "overall_ok": ok,
    }
    print("RESULT_JSON " + json.dumps(result_json, ensure_ascii=False))

    result_file = os.environ.get("ECEJ_RESULT_FILE")
    if result_file:
        try:
            push_line = ("✅ 已推送到飞书" if push_ok
                         else "❌ 推送失败：%s" % push_reason)
            if mail_ok is True:
                mail_line = "✅ 已发送邮件"
            elif mail_ok is False:
                mail_line = "❌ 邮件发送失败：%s" % mail_reason
            else:
                mail_line = "⏭️ %s" % mail_reason
            with open(result_file, "w", encoding="utf-8") as f:
                f.write("| 项目 | 结论 |\n| --- | --- |\n")
                f.write("| e城e家燃气余额 | %s |\n" % report.replace("\n", "<br>"))
                f.write("| 飞书推送 | %s |\n" % push_line)
                f.write("| 邮件推送 | %s |\n" % mail_line)
                f.write("| 整体 | %s |\n" % ("成功" if ok else "失败"))
        except OSError as e:
            log("结果文件写入失败：%s" % e)

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
