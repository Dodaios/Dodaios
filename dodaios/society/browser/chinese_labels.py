"""Chinese page labels and questions in English words, for the rules of ``commit_gate``.

Chinese says the verb before its object as English does ("delete this photo"), so the page
is judged in English words and one set of rules holds for both. Only the judging reads them:
the card shows the page's own words.

A word is read with what stands behind it, because there Chinese says what a thing is: "pay"
is a deed, "pay-method", "pay-record" and "pay-time" are things. A word that is not listed
stays as it is, a word no rule knows. Input vocabulary only, no sentence for a person.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["in_english"]

_HAN: Final[re.Pattern[str]] = re.compile(r"[\u4e00-\u9fff]")
#: The letters of Taiwan and Hong Kong, and those the words below are written with.
_SIMPLIFIED: Final[dict[int, int]] = str.maketrans(
    "確認購買訂閱單結帳賬帐轉匯現發佈傳復覆複刪號戶關閉註銷費續約預"  # i18n-allow
    "權許冊併並請還儲贈賞價賣會員級繳後試開過繼詳編輯選擇錄紀"  # i18n-allow
    "載製進資訊聯絡將嗎這個該與麼樣為額總計應實業務徹獲讀",  # i18n-allow
    "确认购买订阅单结账账账转汇现发布传复复复删号户关闭注销费续约预"  # i18n-allow
    "权许册并并请还储赠赏价卖会员级缴后试开过继详编辑选择录纪"  # i18n-allow
    "载制进资讯联络将吗这个该与么样为额总计应实业务彻获读",  # i18n-allow
)

_WHOSE: Final[str] = "(?:我的|你的|您的|此|该|这个|本|整个)?"  # i18n-allow
_ACCOUNT: Final[str] = f"{_WHOSE}(?:账号|账户)"  # i18n-allow
#: What a control does.
_DEEDS: Final[tuple[tuple[str, str], ...]] = (
    (f"取消{_WHOSE}(?:自动)?(?:订阅|续费|续订)", "cancel subscription"),  # i18n-allow
    ("关闭自动续费|不再续费", "cancel subscription"),  # i18n-allow
    (f"取消{_WHOSE}(?:预订|预约)|退票|退房", "cancel booking"),  # i18n-allow
    ("取消(?=.{0,6}(?:订单|会员|合约|合同))|解约", "cancel"),  # i18n-allow
    ("退订", "unsubscribe"),  # i18n-allow
    ("(?:同意|确认|确定)?并?授权", "authorize"), ("允许", "allow"),  # i18n-allow
    ("加入购物车|添加到购物车", "add to cart"),  # i18n-allow
    ("支付|付款|付费|买单|去拼单|发起拼单", "pay"),  # i18n-allow
    ("缴费|还款", "make payment"), ("确认收货(?!地址)", "release payment"),  # i18n-allow
    ("购买|订购|抢购|买入|开通会员|成为会员", "buy"),  # i18n-allow
    ("下单", "place order"), ("结算|结账", "checkout"),  # i18n-allow
    ("续费|续订", "renew subscription"), ("升级(?=会员|套餐)", "upgrade"),  # i18n-allow
    ("(?:免费|开始|立即)试用", "start free trial"),  # i18n-allow
    ("捐款|捐赠|打赏|赞赏", "donate"), ("出价|竞拍", "bid"),  # i18n-allow
    ("卖出|出售", "sell"), ("充值|储值", "add funds"),  # i18n-allow
    ("提现|取现", "withdraw money"), ("转账|汇款|打款", "transfer"),  # i18n-allow
    ("发红包|塞钱进红包", "send money"), ("订阅", "subscribe"),  # i18n-allow
    ("预订|预约|订票|订座|挂号", "book"), ("回复", "reply"),  # i18n-allow
    ("发送|传送|寄出", "send"), ("提交|送出|递交", "submit"),  # i18n-allow
    ("发布|发表|发帖", "publish"), ("分享|转发", "share"),  # i18n-allow
    (f"(?:注销|停用|关闭){_ACCOUNT}", "close account"),  # i18n-allow
    ("删除|移除|清空(?=回收站|废纸篓|垃圾箱)", "delete"),  # i18n-allow
    ("注销|停用", "deactivate"), ("同意|接受", "accept"),  # i18n-allow
    (f"(?:创建|新建|建立|申请){_ACCOUNT}|注册", "sign up"),  # i18n-allow
)
_DEED: Final[str] = "|".join(word for word, _ in _DEEDS)
_PAYS: Final[str] = (
    "支付|付款|付费|缴费|还款|购买|订购|抢购|买入|下单|结算|结账|续费|续订|捐款|"  # i18n-allow
    "捐赠|充值|储值|提现|取现|转账|汇款|打款|出价|预订|预约|订票|挂号|订阅"  # i18n-allow
)
#: A deed with one of these behind it is a thing, a state or a time: no control does it.
_THING: Final[str] = "|".join((
    f"(?:{_DEED})(?:中(?![的国])|失败|时间|日期|人(?![员物像])|率)",  # i18n-allow
    f"(?:{_PAYS}|提交|发送|传送|发布|发表|分享|转发|回复|注册|授权)"  # i18n-allow
    "(?:方式|方法|[记纪]录|历史|设置|状态|者|须知|说明|协议|原因|政策|流程|规则|"  # i18n-allow
    "条款|管理)",  # i18n-allow
    f"(?:{_PAYS})(?:详情|明细|密码|宝|码|指南|方(?!便)|号(?!码)|限额|凭证|渠道|"  # i18n-allow
    "平台|页面|功能|帮助|列表|中心)|发布会|授权书|同意书",  # i18n-allow
))

#: ``(pattern, English)``; the first one that fits counts.
_WORDS: Final[tuple[tuple[str, str], ...]] = (
    # What was done, is not done, or is only talked about.
    ("已经?阅读并同意", "read and agreed"), ("失败", "failed"),  # i18n-allow
    (f"(?:最近|未|待|可|被|所|的)(?:{_DEED})", "matter"),  # i18n-allow
    (f"已经?(?:{_DEED})|(?:{_DEED})?成功", "was done"),  # i18n-allow
    (f"(?:不|不要|暂不|请勿|别|拒绝)(?:{_DEED})", "don't"),  # i18n-allow
    ("(?:支付|付款)(?:总|金)额|[应实需]付(?:[总金]额|款)?", "amount due"),
    (_THING, "matter"),
    ("(?:我的|管理|查看)订阅", "my subscription"),  # i18n-allow
    # A yes in front of the deed, on a button and in a question.
    (
        "(?:(?:确定|确认|是否)要?|是否(?:确定|确认)|想要|是要|要)"  # i18n-allow
        f"(?=(?:永久|彻底|立即)?(?:{_DEED}))",  # i18n-allow
        "yes and",
    ),
    (f"[你您]?(?:即将|将要|将会|将)(?=.{{0,12}}(?:{_DEED}))", "you are about to"),  # i18n-allow
    ("[你您]可以?", "you can"),  # i18n-allow
    ("(?:请求|申请|想要|希望|将)(?:访问|存取|获[取得]|读取|使用)", "wants to access"),  # i18n-allow
    *_DEEDS,
    # What it is done to, and with what money.
    ("订单", "the order"), ("会员", "membership"), ("账号|账户", "account"),  # i18n-allow
    ("合计|总计|共计|总额|总价|小计", "total"), ("金额", "amount"),  # i18n-allow
    ("扣款|扣费|扣除", "charged"), ("收款人|收款方", "payee"),  # i18n-allow
    ("备注|附言", "memo"), ("访问|存取", "access"), ("隐私", "privacy"),  # i18n-allow
    ("我的", "my"), ("你的|您的", "your"), ("此|该|这个", "the"),  # i18n-allow
    ("所有|全部", "all"), ("信息|资料|数据", "data"), ("照片|相册", "photos"),  # i18n-allow
    ("联系人|通讯录", "contacts"), ("位置|定位", "location"),  # i18n-allow
    ("通知", "notifications"),  # i18n-allow
    # What backs out, goes on or only shows something.
    ("取消", "cancel"), ("关闭", "close"), ("返回", "back"), ("跳过|略过", "skip"),  # i18n-allow
    ("以后再说|稍后|暂不|不用了|不了|不要|拒绝", "not now"), ("保留", "keep"),  # i18n-allow
    ("上一步|上一页", "previous"), ("下一步|下一页", "next"), ("继续", "continue"),  # i18n-allow
    ("确认", "confirm"), ("确定|我?知道了|好的|没问题", "ok"),  # i18n-allow
    ("永久|彻底", "permanently"),  # i18n-allow
    ("立即|立刻|马上|现在|一键|直接|去|前往", "now"),  # i18n-allow
    ("并且|并|和|与", "and"), ("如何|怎么|怎样", "how"), ("为什么", "why"),  # i18n-allow
    ("搜索|搜寻|查找|查询", "search"), ("筛选", "filter"), ("查看", "view"),  # i18n-allow
    ("详情", "details"), ("更多", "more"), ("编辑", "edit"), ("修改", "change"),  # i18n-allow
    ("保存|储存", "save"), ("复制", "copy"), ("下载", "download"),  # i18n-allow
    ("打印", "print"), ("添加|新增", "add"), ("选择", "select"),  # i18n-allow
    ("设置", "settings"), ("帮助", "help"),  # i18n-allow
    ("退出登录|登出|退出", "sign out"), ("登录|登入", "sign in"),  # i18n-allow
    (r"(?<![\u4e00-\u9fff])(?:是的?|好)(?![\u4e00-\u9fff])", "yes"),  # i18n-allow
    (r"(?<![\u4e00-\u9fff])否(?![\u4e00-\u9fff])", "no"),  # i18n-allow
    ("。", ". "), ("、", ", "),
)
_ANY_WORD: Final[re.Pattern[str]] = re.compile("|".join(f"({word})" for word, _ in _WORDS))


def in_english(text: str) -> str:
    """``text`` with the Chinese words the rules know in English; its lines stay lines. What
    is left is parted every two characters, about a word: a short label is a button, a long
    one the title of a mail."""
    if not _HAN.search(text):
        return text
    english = _ANY_WORD.sub(
        lambda found: f" {_WORDS[(found.lastindex or 1) - 1][1]} ", text.translate(_SIMPLIFIED)
    )
    english = re.sub(r"([\u4e00-\u9fff]{2})(?=[\u4e00-\u9fff])", r"\1 ", english)
    return re.sub(r"[ \t]+", " ", english).strip(" ")
