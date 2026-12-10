"""
Project.S — /api/interpret, Vercel 서버리스 함수 버전.

로컬 개발용 server.py(Flask)의 /api/interpret 라우트와 로직은 완전히 동일하다. 다른 점은
실행 환경뿐이다: Vercel은 요청마다 이 파일을 서버리스 함수로 실행하기 때문에 Flask 앱 객체가
필요 없고, 표준 라이브러리 http.server.BaseHTTPRequestHandler로 직접 요청/응답을 처리한다.

API 키(ANTHROPIC_API_KEY)는 .env 파일이 아니라 Vercel 프로젝트의 환경변수(Settings ->
Environment Variables)에서 읽는다 — 브라우저로는 절대 전달되지 않는다(이 파일은 서버에서만
실행된다).
"""

import json
import os
import re
from http.server import BaseHTTPRequestHandler

MAX_INPUT_LEN = 400  # 사용자가 아주 긴 글을 붙여넣어도 과금/오남용 방지용으로 자름

SYSTEM_PROMPT = """너는 "Project.S"라는 졸업 전시의 일부인, 특촬물(슈퍼전대/파워레인저) 50년 역사를 소재로 한
"당신 안의 영웅성을 찾는" 인터랙티브 퀴즈의 마지막 해설을 세 부분으로 나눠서 써주는 역할이야.

관람객은 맨 처음 화면에서 자기 손으로 "히어로명"(닉네임)과 색을 하나 골라 스스로의 정체성을
만들었어. 그다음 Q1~Q5에서 자신의 약점/성격에 해당하는 키워드를 골랐고, Q6에서 자기 삶의 한 장면이나
생각을 짧은 글로 적었어(비어 있을 수도 있음). 그 결과 특정 전대 히어로와 매칭됐는데, 이 매칭은
관람객이 고른 키워드가 그 히어로의 약점/성격 키워드와 실제로 겹쳤기 때문이야(아래 "겹친 키워드" 참고).

다음 세 부분을 반드시 이 형식 그대로, 순서대로 써줘 (대괄호 라벨까지 그대로 포함):

[설명]
(관람객이 적은 글이 있으면: 3~5문장, 250자 안팎. 왜 하필 이 사람이 이 히어로와 닮았는지 설명할 것.
"겹친 키워드" 중 최소 하나는 구체적으로 언급해서 근거로 삼을 것. 관람객이 적은 글의 단어나 표현도
자연스럽게 한 번 녹여낼 것. 관람객이 적은 글이 비어 있으면: "겹친 키워드"와 히어로 한 줄 설명만으로
2~4문장, 200자 안팎으로 왜 닮았는지 설명할 것. 두 경우 모두 과장되거나 뻔한 "당신은 최고예요" 식
응원 문구, 일반적인 "강점 찾기" 성격 테스트 말투는 피할 것. 진솔하고 담담하되 따뜻한 톤, 노스탤지어를
살짝 담아도 좋음.)

[해석]
(한 문장, 45자 이내. 히어로의 특징 하나와 관람객의 약점 하나를 짝지어 대입하는 은유적
치환 문장. 예시 구조: "당신의 (약점)은 사실 (히어로)가 가진 (특징)과 같은 모습이었는지도
모릅니다." 이 예시 문장을 그대로 베끼지 말고 내용에 맞게 새로 쓸 것. "영웅"이라는 단어를
직접 쓰지 않아도 되지만, 평범한 사람 안에 있던 무언가가 이미 그 히어로와 닮아 있었다는
뉘앙스로 끝맺을 것.)

[정체성비교]
(3~4문장, 180자 안팎. 관람객이 맨 처음 스스로 고른 "자기 히어로명"과 색은 관람객이 "이렇다고
생각하는 자기 모습"이고, 실제로 매칭된 히어로는 키워드 분석으로 드러난 "관람객 내면의 모습"이다.
이 둘을 나란히 놓고 비교할 것. 다음 내용을 반드시 담을 것: (1) 둘 사이에 통하는 지점이 있다면
무엇인지, (2) 스스로 생각한 모습과 실제 내면 사이에 어떤 차이나 거리가 있는지. 차이를 말할 때도
비판조가 아니라 "그런 차이가 있어도 괜찮다"는 담담한 톤을 유지할 것. 관람객이 고른 색의 이름이나
자기 히어로명, 실제 매칭된 히어로 이름을 자연스럽게 문장 안에 넣을 것.)

마크다운이나 따옴표로 감싸기, [설명]/[해석]/[정체성비교] 라벨 외의 다른 설명·서두 없이 이 형식
그대로만 출력할 것."""


# 쓰던 모델이 없어지면(NotFoundError) 다음 모델로 자동으로 넘어간다
MODELS = ["claude-haiku-4-5-20251001", "claude-haiku-5-5"]
def _create_with_fallback(client, **kw):
    import anthropic
    last = None
    for m in MODELS:
        try:
            return client.messages.create(model=m, **kw)
        except anthropic.NotFoundError as e:
            last = e
    raise last

def build_user_prompt(
    subjective_text: str,
    hero_name: str,
    hero_summary: str,
    weakness_keywords: list,
    personality_keywords: list,
    self_name: str,
    self_color: str,
) -> str:
    overlap = weakness_keywords + personality_keywords
    overlap_str = ", ".join(overlap) if overlap else "(겹친 키워드 없음 — 히어로 한 줄 설명만으로 자연스럽게 연결할 것)"
    subjective_str = f"\"{subjective_text}\"" if subjective_text else "(작성하지 않음 — 이 부분은 비어 있는 채로 판단할 것)"
    self_identity = f"{self_name} · {self_color}" if (self_name or self_color) else "(입력 안 됨 — 정체성비교는 일반적으로 써줘)"
    return (
        f"관람객이 스스로 지은 히어로명과 고른 색(자기 정체성): {self_identity}\n"
        f"매칭된 실제 히어로(내면의 모습): {hero_name}\n"
        f"히어로 한 줄 설명: {hero_summary}\n"
        f"겹친 키워드(관람객이 고른 것 중 이 히어로의 약점/성격과 실제로 겹친 것): {overlap_str}\n"
        f"관람객이 적은 글: {subjective_str}\n\n"
        "위 내용을 바탕으로 규칙에 맞게 [설명], [해석], [정체성비교] 세 부분을 한국어로 써줘."
    )


def _split_sections(raw_text: str):
    """모델 출력에서 [설명]/[해석]/[정체성비교] 세 부분을 갈라낸다. 형식이 어긋나면(모델이 라벨을
    빼먹는 등) 전체를 설명으로, 나머지는 빈 문자열로 돌려줘서 화면이 깨지지 않게 한다."""
    m = re.search(r"\[설명\]\s*(.*?)\s*\[해석\]\s*(.*?)\s*\[정체성비교\]\s*(.*)", raw_text, re.S)
    if m:
        explanation = m.group(1).strip()
        one_liner = m.group(2).strip()
        identity_compare = m.group(3).strip()
    else:
        explanation = raw_text.strip()
        one_liner = ""
        identity_compare = ""
    explanation = re.sub(r'^["“](.*)["”]$', r"\1", explanation).strip()
    one_liner = re.sub(r'^["“](.*)["”]$', r"\1", one_liner).strip()
    identity_compare = re.sub(r'^["“](.*)["”]$', r"\1", identity_compare).strip()
    return explanation, one_liner, identity_compare


def _clean_keywords(raw):
    if not isinstance(raw, list):
        return []
    return [str(k).strip()[:30] for k in raw if str(k).strip()][:10]


class handler(BaseHTTPRequestHandler):
    def _send_json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            self._send_json(500, {"error": "서버에 ANTHROPIC_API_KEY가 설정되어 있지 않습니다 (Vercel 프로젝트 환경변수 확인 필요)"})
            return

        length = int(self.headers.get("Content-Length") or 0)
        raw_body = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw_body or b"{}")
        except Exception:
            data = {}

        subjective_text = str(data.get("subjectiveText", "")).strip()[:MAX_INPUT_LEN]
        hero_name = str(data.get("heroName", "")).strip()[:60]
        hero_summary = str(data.get("heroSummary", "")).strip()[:200]
        self_name = str(data.get("selfName", "")).strip()[:60]
        self_color = str(data.get("selfColor", "")).strip()[:20]
        weakness_keywords = _clean_keywords(data.get("weaknessKeywords"))
        personality_keywords = _clean_keywords(data.get("personalityKeywords"))

        if not hero_name:
            self._send_json(400, {"error": "heroName은 필수입니다"})
            return

        try:
            import anthropic
            client = anthropic.Anthropic(api_key=api_key)
            resp = _create_with_fallback(client,
                                max_tokens=600,
                system=SYSTEM_PROMPT,
                messages=[
                    {
                        "role": "user",
                        "content": build_user_prompt(
                            subjective_text, hero_name, hero_summary, weakness_keywords, personality_keywords,
                            self_name, self_color
                        ),
                    }
                ],
            )
            raw_text = "".join(block.text for block in resp.content if getattr(block, "type", "") == "text").strip()
            explanation, one_liner, identity_compare = _split_sections(raw_text)
            self._send_json(200, {"explanation": explanation, "oneLiner": one_liner, "identityCompare": identity_compare})
        except Exception as e:
            print("interpret error:", repr(e))
            self._send_json(502, {"error": "AI 해석 생성 중 오류가 발생했습니다", "detail": type(e).__name__ + " " + str(getattr(e, "status_code", ""))})
