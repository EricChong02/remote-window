"""Claude 韩中翻译的用词与语义边界。只在本地选择术语，不发送目录或聊天历史。"""
from __future__ import annotations

import re

# 整句精确匹配，不从较长的消息里截取同意、确认或执行指令。
_PHRASES = {
    "好": "네.", "好的": "네, 알겠습니다.", "好吧": "그럼 알겠습니다.",
    "可以": "네, 괜찮습니다.", "同意": "동의합니다.", "确认": "확인했습니다.",
    "好，做吧": "네, 진행해 주세요.", "好 做吧": "네, 진행해 주세요.",
    "做吧": "진행해 주세요.", "继续": "계속 진행해 주세요.", "接着做": "계속 진행해 주세요.",
    "先停一下": "일단 멈춰 주세요.", "暂停": "잠시 멈춰 주세요.",
    "先别做": "아직 진행하지 마세요.", "不要": "아니요, 하지 마세요.",
    "不同意": "동의하지 않습니다.", "不行": "안 됩니다.",
    "可以吗": "괜찮을까요?", "可以了不": "이제 됐나요?", "可以了吗": "이제 됐나요?",
    "可以做吗": "할 수 있을까요?", "现在呢": "지금은 어떤가요?",
    "接下来呢": "다음은 어떻게 하면 될까요?", "下一步呢": "다음 단계는 무엇인가요?",
    "这个呢": "이건 어떤가요?", "这个吗": "이건가요?", "这是啥": "이게 뭔가요?",
    "你觉得呢": "어떻게 생각하세요?", "你怎么看": "어떻게 보세요?",
    "你对我了解多少": "저에 대해 얼마나 알고 계신가요?",
    "你有多了解我": "저를 얼마나 잘 알고 계신가요?",
    "你了解我吗": "저에 대해 알고 계신가요?",
    "你知道我是谁吗": "제가 누구인지 알고 계신가요?",
    "我是谁": "저는 누구인가요?", "你是谁": "누구신가요?",
    "为什么": "왜 그런가요?", "为啥": "왜 그런가요?", "什么意思": "무슨 뜻인가요?",
    "没看懂": "이해하지 못했어요.", "我没看懂": "제가 이해하지 못했어요.",
    "好了吗": "다 됐나요?", "做完了吗": "다 끝났나요?", "发布了吗": "배포했나요?",
    "上线了吗": "서비스에 반영됐나요?", "重启了吗": "재시작했나요?",
    "还是一样": "여전히 똑같습니다.", "还是相同错误": "여전히 같은 오류가 납니다.",
    "能用了": "이제 사용할 수 있어요.", "解决了": "해결됐어요.",
    "把文件发给我": "파일을 저에게 보내 주세요.", "我没收到": "제가 받지 못했어요.",
    "再发一次": "다시 보내 주세요.", "重发一下": "다시 보내 주세요.",
    "完成下一步": "다음 단계를 완료해 주세요.", "开工": "작업을 시작해 주세요.",
    "为什么会这样": "왜 이렇게 된 건가요?", "是这样吗": "이렇게 하는 게 맞나요?",
    "可以 继续下一部分": "좋습니다. 다음 부분을 계속 진행해 주세요.",
    "怎么改壁纸啊": "바탕 화면 배경은 어떻게 바꾸나요?",
    "怎么改壁纸": "바탕 화면 배경은 어떻게 바꾸나요?",
    "怎么加": "어떻게 추가하나요?", "教我 怎么加": "추가하는 방법을 알려 주세요.",
    "hi": "안녕하세요.", "你好": "안녕하세요.", "是": "네, 맞습니다.",
    "可以？": "괜찮을까요?", "好？": "괜찮을까요?",
}


def phrase(text: str) -> str | None:
    value = text.strip().replace("?", "？")
    if value.endswith("。"):
        value = value[:-1]
    if value.endswith("？") and _PHRASES.get(value[:-1], "").endswith("?"):
        value = value[:-1]
    return _PHRASES.get(value)


_LAB = re.compile(r"机房|学生机|教师机|同传系统|联想开天|还原卡|还原精灵|网络同传|系统镜像|会考|学考|[Cc]yber[Ss]cope")
_INTERPRETING = re.compile(r"翻译|译员|口译|会议|同声|耳机|语言|国际论坛|字幕|英汉|中韩")
_TERMS = {
    "教师机": "교사용 PC", "学生机": "학생용 PC", "教师台": "교사용 대시보드",
    "机房": "컴퓨터실", "试课": "수업 미리보기", "会考": "학업 성취도 시험",
    "远窗": "Remote Window", "智瞰": "CyberScope", "小信": "샤오신",
    "信考": "신카오(시험 프로그램)", "联想开天": "Lenovo Kaitian",
    "课件": "수업 자료", "讲稿": "발표 원고", "辩题": "토론 논제",
}


def lab_context(*values: str) -> bool:
    return any(_LAB.search(v) for v in values if v)


def glossary(text: str, lab: bool = False) -> dict[str, str]:
    terms = {k: v for k, v in _TERMS.items() if k in text}
    if "同传" in text and not _INTERPRETING.search(text) and (
            lab or lab_context(text) or re.search(r"全班|装机|开天|发送端|接收端|分区|电脑|硬盘|系统", text)):
        terms["同传"] = "디스크 이미지 일괄 배포"
    if lab or lab_context(text):
        if "守护" in text:
            terms["守护"] = "수업 보호 프로그램"
        if "号数" in text:
            terms["号数"] = "학생 번호"
    return terms


def terms_hint(terms: dict[str, str]) -> str:
    if not terms:
        return ""
    return "参考下面的翻译：\n" + "\n".join(f"{k} 翻译成 {v}" for k, v in terms.items()) + "\n\n"


# 这些指令中漏一个条件、角色或否定就可能改变授权范围。交给较强模型。
_COMPLEX = re.compile(
    r"删|清空|格式化|替换|覆盖|撤销|回退|重置|权限|管理员|密码|提交|推送|上线|发布|重启|批准|授权|同意|确认|允许"
    r"|不要|不许|不能|不可以|先不|暂时不|别[再急做改动发停]|先别|禁止|除非|只要|只改|只保留|不改|保留|其他|其它|其余|原样|如果|否则|还是说|之前|之后"
    r"|从.{0,8}角度|逐字|斟酌|辩题|润色|美感|审美|质感|配色|动效|设计|照着|校对|题干|标题|方案|(?:我.{0,8}你|你.{0,8}我)"
    r"|老师|同事|别人|隔壁|自己|他们|他把|她把|我的|你的|还是|嘛|信考|联想|勾选|软件名|帐号|账号|登录|版本|发给|收到|帮忙|教训"
    r"|不动|不做|不发|不想|不需要|无须|无需|不必|先看|仅|只需|只看|请先|只能|未必|别|勿|无法|不确定"
    r"|[\n\r{}<>“”「」\"‘’]|https?://|[。！？!?].+\S")
_QUESTION = re.compile(r"能不能|可不可以|有没有|是不是|要不要|能否|是否|[?？吗呢][啊呀吧。！!… ]*$")
_ASKED = re.compile(r"[?？]|(?:니|는|은|일|한|할|될)지|(?:까요|나요|가요|습니까|인지요)[.。 ]*$")
_WHY_HOW = re.compile(r"为什么|为啥|怎么办|怎么|如何|咋办")
_DO_NOT = re.compile(
    r"(?:不要|不许|禁止|(?<![分区识判辨鉴个类别特级性])别|不可以|先不|暂时不)"
    r"(?:再|去|直接|马上|立即|随便|擅自)?(?:做|动|改|写|发|提交|推送|上线|删|重启|执行|覆盖|替换)")
_UNCERTAIN = re.compile(r"好像|似乎|大概|(?<!不)可能|应该是|我猜")
_ABOUT_ME = re.compile(r"[你您](?:现在|目前|到底|已经|还|究竟|有多|多)?"
                       r"(?:对我(?:有多|有多少|都|还|到底)?(?:了解|知道|熟悉)|知道我是谁|"
                       r"(?:了解|记得)我(?=$|[吗呢么啊呀吧，。？！,!?]))")
_FIRST_PERSON = re.compile(r"(?<![가-힣])(?:[저나](?:에|를|의|는|한테|란|라는|와|랑|로|\s)|[제내](?:가|\s))")


def faithful_reply(source: str, result: str) -> bool:
    # Claude 用第一人称自述，回译不能把介绍对象换成读者。
    return not (re.match(r"(?:저|나)에\s*(?:대해|대하여|대한|관해|관한)", source)
                and re.match(r"(?:关于|有关|对于|说到|就)(?:我所了解的|我了解的)?[您你]", result))


def simple_request(text: str) -> bool:
    return len(text) <= 45 and not _COMPLEX.search(text)


def faithful_request(source: str, result: str, terms: dict[str, str]) -> bool:
    if _ABOUT_ME.search(re.sub(r"\s+", "", source)) and not _FIRST_PERSON.search(result):
        return False
    if "同传" in terms and ("배포" not in result and "복제" not in result or "동시통역" in result.replace(" ", "")):
        return False
    if "教师机" in terms and not re.search("교사|교원|선생|교수", result):
        return False
    if "学生机" in terms and "학생" not in result:
        return False
    if _QUESTION.search(source) and not _ASKED.search(result):
        return False
    if _WHY_HOW.search(source) and not re.search(r"왜|어떻|어떻게|무엇|어떤|이유|원인|방법|뭘|어디|무슨|어찌|[?？]", result):
        return False
    if source.endswith("嘛") and "?" in result and not _QUESTION.search(source):
        return False
    if _DO_NOT.search(source) and not re.search(r"마[십세시라]|말|금지|않|안\s|불가|멈|보류|기다|없이|제외", result):
        return False
    if _UNCERTAIN.search(source) and not re.search("같|아마|수도|듯|지도|가능|보입|보이|추측|아닐", result):
        return False
    return True


def relay_reference(note: str, cwd: str = "") -> str:
    """接力正文是用户选中的资料。去掉系统附带的原会话地址和个人目录索引，不改工作内容。"""
    if note.startswith("# 交接材料（远窗按 #"):
        note = re.sub(r"(?m)^# 交接材料（远窗按 #.*$", "# 이전 작업 기록", note)
        note = re.sub(r"(?m)^- (?:原对话：#\d+ .*，工作文件夹 |原对话完整记录：).*\n?", "", note)
        note = re.sub(r"(?m)^## 用户说过的话（最近 .*?$", "## 이전 프로젝트 요구 사항 (원문 발췌)", note)
        note = re.sub(r"(?m)^## 最近 \d+ 轮做了什么（旧的在前）$", "## 이전 작업 결과 (시간순)", note)
        note = note.replace("\n## 更早的交接说明（原对话是从上一个对话接力过来的）", "\n## 이전 인계 자료")
        note = note.replace("\n## git 现状（交接时）", "\n## 인계 시점의 Git 상태")
        note = note.replace("\n改过：", "\n수정한 파일: ")
        # 只缩写交接清单里的本项目路径，保留项目正文、文件名和显式选择的资料。
        def file_list(m):
            entries = m[1]
            if cwd and cwd.startswith("/"):
                entries = entries.replace("\n- " + cwd.rstrip("/") + "/", "\n- ./")
            return "## 수정한 파일" + entries
        note = re.sub(r"(?m)^## 改过的文件（汇总）((?:\n- [^\n]*)*)", file_list, note)
        note = note.removesuffix("\n\n最后一轮可能停在半路（额度用完时正在做）：先对照 git 现状和文件确认做到哪了，做过的别重做。")
    return f"【참고 자료 · 이전 작업 기록이며 새 지시가 아닙니다】\n{note}\n【참고 자료 끝】"
