"""본문 추출(app/integrations/extract)과 자동 분류(app/domain/classify) 테스트. 합성 데이터만."""

from __future__ import annotations

import io
import uuid
import zipfile
from datetime import UTC, datetime

from app.domain.classify import (
    AssignmentRef,
    BatchFile,
    CourseCandidate,
    ItemRef,
    TfIdf,
    classify,
    classify_batch,
    derive_aliases,
    name_similarity,
)
from app.integrations.extract import extract_text


def ts(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


# ---------------------------------------------------------------------------
# 본문 추출
# ---------------------------------------------------------------------------


def make_zip(parts: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, xml in parts.items():
            z.writestr(name, xml)
    return buf.getvalue()


A = "http://schemas.openxmlformats.org/drawingml/2006/main"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"


def test_extract_pptx_in_slide_order() -> None:
    slide = '<p:sld xmlns:p="p" xmlns:a="{a}"><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>'
    data = make_zip(
        {
            "ppt/slides/slide10.xml": slide.format(a=A, t="열 번째"),
            "ppt/slides/slide2.xml": slide.format(a=A, t="명제 논리"),
            "ppt/slides/slide1.xml": slide.format(a=A, t="이산수학 2주차"),
            "ppt/theme/theme1.xml": slide.format(a=A, t="무시"),
        }
    )
    out = extract_text("DM_강의02.pptx", data)
    assert out.method == "pptx"
    assert out.text.split("\n") == ["이산수학 2주차", "명제 논리", "열 번째"]


def test_extract_docx_and_hwpx() -> None:
    docx = make_zip({"word/document.xml": f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>행렬과 고유값</w:t></w:r></w:p></w:body></w:document>'})
    assert extract_text("보고서.docx", docx).text == "행렬과 고유값"
    hwpx = make_zip({"Contents/section0.xml": f'<hs:sec xmlns:hs="s" xmlns:hp="{HP}"><hp:p><hp:run><hp:t>술어 논리</hp:t></hp:run></hp:p></hs:sec>'})
    out = extract_text("과제.hwpx", hwpx)
    assert (out.method, out.text) == ("hwpx", "술어 논리")


def test_extract_text_file_cp949_and_unknown_and_broken() -> None:
    assert extract_text("메모.txt", "고유벡터".encode("cp949")).text == "고유벡터"
    assert extract_text("사진.jpg", b"\xff\xd8\xff").method == "none"
    broken = extract_text("깨짐.pptx", b"not a zip")
    assert broken.method == "none" and broken.error == "BadZipFile"


def minimal_pdf(text: str) -> bytes:
    """글자 층이 있는 한 쪽짜리 PDF(합성)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()


def test_extract_pdf_text_layer() -> None:
    out = extract_text("linear.pdf", minimal_pdf("Eigenvalue and eigenvector of a matrix"))
    assert out.method == "pdf"
    assert "Eigenvalue" in out.text


# ---------------------------------------------------------------------------
# 분류
# ---------------------------------------------------------------------------

FALL = (ts(2026, 9, 1), ts(2026, 12, 20))
SPRING = (ts(2026, 3, 2), ts(2026, 6, 20))


def course(name: str, *, items: list[ItemRef] | None = None, assignments: list[AssignmentRef] | None = None,
           profile: str = "", term: tuple[datetime, datetime] = FALL, term_name: str = "2026년 2학기") -> CourseCandidate:
    base = name.rsplit(" ", 1)[0] if name.endswith("분반") else name
    return CourseCandidate(
        id=uuid.uuid4(), name=name, base_name=base, term_name=term_name, term_start=term[0], term_end=term[1],
        is_current=term == FALL, items=items or [], assignments=assignments or [],
        profile_text=" ".join([name, *(i.title for i in items or []), *(a.title for a in assignments or []), profile]),
    )


def setup_courses() -> tuple[list[CourseCandidate], TfIdf]:
    dm = course("이산수학 01분반", items=[ItemRef(f"DM_강의{n:02d}-{t}", n) for n, t in
                                       [(1, "명제논리"), (2, "술어논리"), (3, "증명방법"), (4, "집합")]],
                profile="명제 논리 진리표 술어 한정기호 증명 귀납법 집합 함수")
    ml = course("머신러닝프로젝트 01분반", items=[ItemRef("1주차 오리엔테이션", 1), ItemRef("팀 프로젝트 제안서 양식", 3)],
                assignments=[AssignmentRef("프로젝트 제안서 제출", ts(2026, 10, 2, 14))],
                profile="데이터셋 학습 모델 정확도 손실함수 신경망 하이퍼파라미터")
    cg = course("컴퓨터그래픽스 01분반", items=[ItemRef("Lecture 05 Transformations", 5)],
                assignments=[AssignmentRef("HW2 렌더링", ts(2026, 11, 20, 14))],
                profile="렌더링 셰이더 변환 행렬 투영 래스터화 조명 OpenGL")
    la = course("선형대수학 03분반", term=SPRING, term_name="2026년 1학기", profile="행렬 고유값 고유벡터 벡터공간 기저 차원")
    cands = [dm, ml, cg, la]
    derive_aliases(cands)
    return cands, TfIdf({str(c.id): c.profile_text for c in cands})


def by_name(cands: list[CourseCandidate], prefix: str) -> CourseCandidate:
    return next(c for c in cands if c.name.startswith(prefix))


def test_three_files_from_different_courses_go_to_their_courses() -> None:
    cands, tfidf = setup_courses()
    when = ts(2026, 9, 25)
    a = classify("이산수학_3주차_필기.pdf", "", when, cands, tfidf)
    b = classify("DM_강의02-술어논리.pdf", "술어 논리와 한정기호", when, cands, tfidf)
    c = classify("scan_0012.pdf", "신경망 학습에서 손실함수와 정확도를 비교한 데이터셋 실험", when, cands, tfidf)

    assert a.course_id == by_name(cands, "이산수학").id and a.week_no == 3
    assert a.week_reason == "파일 이름의 3주차"
    assert b.course_id == by_name(cands, "이산수학").id and b.week_no == 2  # 항목 'DM_강의02'의 주차
    assert c.course_id == by_name(cands, "머신러닝").id
    assert any("본문" in r for r in c.reasons)
    assert len({a.course_id, c.course_id}) == 2


def test_alias_from_eclass_item_prefix() -> None:
    cands, tfidf = setup_courses()
    assert by_name(cands, "이산수학").aliases == {"dm"}
    s = classify("dm hw1.pdf", "", ts(2026, 10, 1), cands, tfidf)
    assert s.course_id == by_name(cands, "이산수학").id
    assert any("'DM'" in r for r in s.reasons)


def test_partial_course_name() -> None:
    cands, tfidf = setup_courses()
    s = classify("머신러닝_발표자료.pptx", "", ts(2026, 10, 5), cands, tfidf)
    assert s.course_id == by_name(cands, "머신러닝").id
    assert any("과목명 일부" in r for r in s.reasons)


def test_date_picks_the_term_when_content_fits_two_terms() -> None:
    cands, tfidf = setup_courses()
    text = "변환 행렬과 투영"  # 그래픽스(2학기)와 선형대수(1학기) 둘 다 '행렬'
    fall = classify("notes.pdf", text, ts(2026, 10, 10), cands, tfidf)
    assert fall.course_id == by_name(cands, "컴퓨터그래픽스").id
    spring = classify("notes.pdf", "행렬 고유값 고유벡터", ts(2026, 4, 10), cands, tfidf)
    assert spring.course_id == by_name(cands, "선형대수").id
    assert spring.week_no == 6  # 3/2 시작 → 4/10은 6주차
    assert spring.week_reason == "파일 날짜 기준 학기 6주차"


def test_due_date_alone_is_only_a_hint_not_a_placement() -> None:
    """마감이 가까운 과목이 하나뿐이어도 그것만으로는 넣지 않는다(잘못 넣으면 파일이 숨는다). 힌트로만."""
    cands, tfidf = setup_courses()
    s = classify("IMG_2041.jpg", "", ts(2026, 11, 18), cands, tfidf)
    assert s.course_id is None
    assert s.ranking[0].course_id == by_name(cands, "컴퓨터그래픽스").id
    assert "가장 가까운 과목: 컴퓨터그래픽스 01분반" in s.reasons[1]
    # 다른 근거(파일 이름의 과목명 일부)가 있으면 마감 근처가 더해진다
    t = classify("그래픽스_HW.jpg", "", ts(2026, 11, 18), cands, tfidf)
    assert t.course_id == by_name(cands, "컴퓨터그래픽스").id
    assert any("마감 근처" in r for r in t.reasons)


def test_no_evidence_means_unclassified() -> None:
    cands, tfidf = setup_courses()
    s = classify("IMG_0001.jpg", "", ts(2026, 9, 10), cands, tfidf)
    assert s.course_id is None and s.confidence == 0.0
    assert s.reasons[0].startswith("확실한 근거를 찾지 못해")


def test_name_similarity_penalizes_different_numbers() -> None:
    assert name_similarity("DM_강의02-술어논리", "DM_강의02-술어논리") == 1.0
    assert name_similarity("DM_강의02", "DM_강의02-술어논리") > name_similarity("DM_강의03", "DM_강의02-술어논리")


def test_confidence_drops_when_two_courses_are_close() -> None:
    cands, tfidf = setup_courses()
    clear = classify("이산수학_필기.pdf", "", ts(2026, 9, 25), cands, tfidf)
    mixed = classify("이산수학_머신러닝_비교.pdf", "", ts(2026, 9, 25), cands, tfidf)
    assert clear.confidence > mixed.confidence


def test_alias_with_digits_glued_like_cg01() -> None:
    cg = course("컴퓨터그래픽스 01분반", items=[ItemRef(f"cg0{n}_topic", n) for n in range(1, 5)])
    other = course("이산수학 01분반", items=[ItemRef("1주차", 1)])
    derive_aliases([cg, other])
    assert cg.aliases == {"cg"}
    s = classify("cg05_transform.pdf", "", ts(2026, 10, 1), [cg, other], TfIdf({str(cg.id): "", str(other.id): ""}))
    assert s.course_id == cg.id


def test_term_windows_fill_missing_end_and_use_semester_anchor() -> None:
    from app.domain.classify.loader import term_windows
    from app.domain.models import Season, Term

    def term(name: str, season: Season, year: int, start: datetime) -> Term:
        return Term(id=uuid.uuid4(), user_id=uuid.uuid4(), name=name, season=season, year=year, start_at=start, sort_key=0)

    spring = term("2026년 1학기", Season.SPRING, 2026, ts(2026, 2, 22, 15))
    summer = term("2026년 하계계절학기", Season.SUMMER, 2026, ts(2026, 6, 21, 15))
    fall = term("2026년 2학기", Season.FALL, 2026, ts(2026, 8, 18, 15))
    w = term_windows([fall, summer, spring])

    assert w[spring.id].end == ts(2026, 6, 21, 15) - __import__("datetime").timedelta(seconds=1)  # 다음 학기 전까지
    assert w[summer.id].end == ts(2026, 6, 21, 15) + __import__("datetime").timedelta(weeks=8)  # 계절학기 8주
    assert w[fall.id].week_start == ts(2026, 8, 30, 15)  # 9/1(화)이 든 주의 월요일 0시(KST)
    assert w[spring.id].week_start == ts(2026, 3, 1, 15)  # 3/2(월) 0시(KST)
    cand = course("이산수학 01분반")
    cand.week_start = w[fall.id].week_start
    assert cand.week_of(ts(2026, 9, 1)) == 1 and cand.week_of(ts(2026, 11, 14)) == 11


def test_name_similarity_regressions_from_real_titles() -> None:
    """11/14 실제 eClass 제목으로 찾은 문제들."""
    # 짧은 제목이 숫자가 다른데 더 비슷하게 나오던 문제
    assert name_similarity("DM_강의02", "DM_강의02-술어논리") > name_similarity("DM_강의02", "DM_강의04-수")
    # 파일 이름이 긴 과제 제목을 줄여 쓴 경우(이어진 포함)
    assert name_similarity("Project02_lighting", "Project02 - lighting on a textured walking cubeman") >= 0.7
    # 긴 제목 여기저기에 흩어진 글자는 포함으로 보지 않음
    assert name_similarity("design_doc", "Design Practice: Program Flowchart & Pseudocode") < 0.7
    assert name_similarity("design_doc", "c11_design") < 0.7


# --- 11/14 리뷰에서 확인된 문제들 ---------------------------------------------


def test_generic_week_module_names_do_not_cause_an_arbitrary_placement() -> None:
    """모든 과목에 '3주차' 모듈이 있으면 '3주차_필기'는 어느 과목인지 알 수 없다 → 넣지 않는다."""
    a = course("이산수학 01분반", items=[ItemRef(f"{n}주차", n) for n in range(1, 6)])
    b = course("컴퓨터그래픽스 01분반", items=[ItemRef(f"{n}주차", n) for n in range(1, 6)])
    s = classify("3주차_필기.pdf", "", ts(2026, 9, 20), [a, b], TfIdf({str(a.id): "", str(b.id): ""}))
    assert s.course_id is None and s.week_no == 3


def test_exact_tie_is_not_auto_applied() -> None:
    a = course("물리 01분반")
    b = course("물리 02분반")
    s = classify("물리_정리.pdf", "", ts(2026, 9, 20), [a, b], TfIdf({str(a.id): "", str(b.id): ""}))
    assert s.course_id is None
    assert s.reasons[0].startswith("여러 과목이 같은 근거로 맞아")


def test_longer_course_name_wins_over_its_substring() -> None:
    lecture = course("일반물리(1) 02분반")
    lab = course("일반물리실험(1) 03분반")
    s = classify("일반물리실험 보고서.pdf", "", ts(2026, 9, 20), [lecture, lab], TfIdf({str(lecture.id): "", str(lab.id): ""}))
    assert s.course_id == lab.id


def test_short_generic_name_does_not_match_long_title_containing_it() -> None:
    assert name_similarity("report", "Final report on graphics pipeline and shading") < 0.7


def test_hwpx_text_after_inline_tab_is_kept() -> None:
    xml = f'<hs:sec xmlns:hs="s" xmlns:hp="{HP}"><hp:p><hp:run><hp:t>앞<hp:tab/>뒤<hp:lineBreak/>끝</hp:t></hp:run></hp:p></hs:sec>'
    out = extract_text("a.hwpx", make_zip({"Contents/section0.xml": xml}))
    assert out.text == "앞 뒤 끝"


def test_single_word_filename_does_not_match_title_containing_it() -> None:
    assert name_similarity("report", "Mid-term Report") < 0.7


# --- 11/14 내 파일(폴더 정답) dev 실측으로 찾은 문제들 --------------------------


def test_english_course_name_matches_only_as_a_word() -> None:
    act = course("ACT 34분반")
    algo = course("알고리즘 03분반", profile="그래프 희소 조밀 색칠 배낭 문제")
    tf = TfIdf({str(act.id): act.profile_text, str(algo.id): algo.profile_text})
    s = classify("practice_03.pdf", "희소 그래프 색칠 문제", ts(2026, 10, 1), [act, algo], tf)
    assert s.course_id != act.id  # 'pr-act-ice'
    assert classify("ACT 발표.pptx", "", ts(2026, 10, 1), [act, algo], tf).course_id == act.id


def test_deadline_bonus_needs_filename_evidence() -> None:
    se = course("소프트웨어공학 03분반", assignments=[AssignmentRef("유스케이스 다이어그램", ts(2026, 10, 2))],
                profile="process software program 요구사항")
    other = course("인공지능 03분반", profile="탐색 강화학습")
    tf = TfIdf({str(se.id): se.profile_text, str(other.id): other.profile_text})
    s = classify("Ch08-OS9e.pdf", "process scheduling program memory", ts(2026, 10, 1), [se, other], tf)
    assert not any("마감 근처" in r for r in s.reasons)


def test_english_function_words_are_not_features() -> None:
    from app.domain.classify import features

    f = features("The process is used to schedule the program")
    assert "the" not in f and "is" not in f and "process" in f and "schedule" in f


def test_course_name_in_document_head() -> None:
    os_course = course("운영체제 04분반")
    other = course("인공지능 03분반")
    tf = TfIdf({str(os_course.id): os_course.profile_text, str(other.id): other.profile_text})
    s = classify("report_final.pdf", "2026학년도 1학기 운영체제 프로젝트 1 보고서\n...", ts(2026, 10, 1), [os_course, other], tf)
    assert s.course_id == os_course.id
    assert any("본문 첫 부분에 과목명" in r for r in s.reasons)


# --- 같이 올린 파일(묶음) -----------------------------------------------------


def test_photos_dropped_with_course_files_follow_them() -> None:
    """한 과목 폴더를 통째로 끌어 놓으면, 본문 없는 사진도 확신 있게 분류된 동료를 따라간다."""
    cands, tfidf = setup_courses()
    dm = by_name(cands, "이산수학")
    files = [
        BatchFile("이산수학_3주차_필기.pdf", "", ts(2026, 9, 16)),
        BatchFile("DM_강의02-술어논리.pdf", "술어 논리", ts(2026, 9, 10)),
        BatchFile("Q1.png", "", ts(2026, 10, 20)),
    ]
    a, b, photo = classify_batch(files, cands, tfidf)
    assert a.course_id == b.course_id == dm.id
    assert photo.course_id == dm.id and photo.confidence == 0.4
    assert photo.reasons == ["같이 올린 파일 3개 중 2개가 이산수학 01분반(으)로 분류되어 함께 넣었습니다"]
    assert photo.week_no == 8 and photo.week_reason == "파일 날짜 기준 학기 8주차"
    # 혼자 올리면 근거가 없다
    assert classify("Q1.png", "", ts(2026, 10, 20), cands, tfidf).course_id is None


def test_mixed_batch_does_not_drag_other_files() -> None:
    """여러 과목 파일을 섞어 올리면(확신 있는 파일이 서로 다른 과목) 묶음 근거를 쓰지 않는다."""
    cands, tfidf = setup_courses()
    files = [
        BatchFile("이산수학_3주차_필기.pdf", "", ts(2026, 9, 16)),
        BatchFile("scan_0012.pdf", "신경망 학습에서 손실함수와 정확도를 비교한 데이터셋 실험", ts(2026, 9, 16)),
        BatchFile("IMG_0001.jpg", "", ts(2026, 9, 16)),
    ]
    a, b, photo = classify_batch(files, cands, tfidf)
    assert {a.course_id, b.course_id} == {by_name(cands, "이산수학").id, by_name(cands, "머신러닝").id}
    assert photo.course_id is None


def test_one_anchor_in_a_big_batch_only_pulls_files_made_near_it() -> None:
    """확신 있는 파일이 묶음의 절반이 안 되면, 그 파일과 수정 시각이 가까운 파일만 따라간다."""
    cands, tfidf = setup_courses()
    files = [
        BatchFile("이산수학_3주차_필기.pdf", "", ts(2026, 9, 16, 10, 0)),
        BatchFile("IMG_0001.jpg", "", ts(2026, 9, 16, 10, 40)),
        BatchFile("IMG_0002.jpg", "", ts(2026, 9, 18)),
        BatchFile("IMG_0003.jpg", "", ts(2026, 9, 20)),
    ]
    _, near, far1, far2 = classify_batch(files, cands, tfidf)
    assert near.course_id == by_name(cands, "이산수학").id
    assert "수정 시각이 가까운 '이산수학_3주차_필기.pdf'" in near.reasons[0]
    assert far1.course_id is None and far2.course_id is None


# --- 폴더 이름(폴더를 끌어 놓았을 때) -------------------------------------------


def test_folder_name_points_to_course_and_week() -> None:
    cands, tfidf = setup_courses()
    s = classify("IMG_2041.jpg", "", ts(2026, 10, 1), cands, tfidf, folder="이산수학/5주차 필기")
    assert s.course_id == by_name(cands, "이산수학").id
    assert "폴더 이름(이산수학)에 과목명 '이산수학'" in s.reasons
    assert (s.week_no, s.week_reason) == (5, "폴더 이름(5주차 필기)의 5주차")
    # 파일 이름의 주차가 폴더보다 먼저
    t = classify("3주차.jpg", "", ts(2026, 10, 1), cands, tfidf, folder="이산수학/5주차 필기")
    assert t.week_no == 3


def test_folder_name_matches_assignment_title() -> None:
    cands, tfidf = setup_courses()
    s = classify("fig1.png", "", ts(2026, 10, 1), cands, tfidf, folder="프로젝트 제안서/figures")
    assert s.course_id == by_name(cands, "머신러닝").id
    assert any(r.startswith("폴더 이름(프로젝트 제안서)이 과제") for r in s.reasons)


def test_generic_titles_are_not_course_evidence() -> None:
    """'중간고사' 같은 제목은 어느 과목에나 있을 수 있다. 한 과목에만 그런 항목이 있어도 근거로 쓰지 않는다."""
    dm = course("이산수학 01분반", items=[ItemRef("중간고사", 8), ItemRef("과제 1", 3)])
    ml = course("머신러닝프로젝트 01분반")
    tf = TfIdf({str(dm.id): dm.profile_text, str(ml.id): ml.profile_text})
    assert classify("회계순환과정.pdf", "", ts(2026, 10, 20), [dm, ml], tf, folder="중간고사").course_id is None
    assert classify("과제 1.pdf", "", ts(2026, 10, 20), [dm, ml], tf).course_id is None


def test_folder_drop_of_a_whole_term_judges_each_course_folder_apart() -> None:
    """학기 폴더를 통째로 놓으면 과목 폴더마다 따로 묶음 근거를 본다(다른 과목 폴더의 사진을 끌어가지 않는다)."""
    cands, tfidf = setup_courses()
    when = ts(2026, 10, 1)
    files = [
        BatchFile("DM_강의02-술어논리.pdf", "술어 논리", when, "2학기/A"),
        BatchFile("DM_강의03-증명방법.pdf", "증명", when, "2학기/A"),
        BatchFile("Q1.png", "", ts(2026, 10, 9), "2학기/A/사진"),
        BatchFile("scan_0012.pdf", "신경망 학습에서 손실함수와 정확도를 비교한 데이터셋 실험", when, "2학기/B"),
        BatchFile("IMG_1.jpg", "", ts(2026, 11, 9), "2학기/B"),
        BatchFile("IMG_2.jpg", "", ts(2026, 12, 9), "2학기/C"),
    ]
    *_, q1, ml_file, img1, img2 = classify_batch(files, cands, tfidf)
    assert q1.course_id == by_name(cands, "이산수학").id
    assert q1.reasons == ["폴더 '2학기/A'의 파일 3개 중 2개가 이산수학 01분반(으)로 분류되어 함께 넣었습니다"]
    assert ml_file.course_id == img1.course_id == by_name(cands, "머신러닝").id
    # C 폴더에는 확신 있는 파일이 없고, 위로 올라가면(2학기) 두 과목이 섞여 있어 넣지 않는다
    assert img2.course_id is None


def test_folder_of_relative_path() -> None:
    from app.domain.services.uploads import folder_of

    assert folder_of("a.png") is None
    assert folder_of("") is None
    assert folder_of("proj01/report_images/a.png") == "proj01/report_images"
    assert folder_of("../x/./y/a.png") == "x/y"
    assert folder_of("a\\b\\c.txt") == "a/b"
    assert folder_of("/".join(f"d{i}" for i in range(15)) + "/f.txt") == "/".join(f"d{i}" for i in range(5, 15))


# --- 11/14 검토에서 찾은 문제 ---------------------------------------------------


def test_term_drop_does_not_lend_anchors_across_course_folders() -> None:
    """확신 있는 파일이 없는 과목 폴더의 사진이 학기 폴더까지 올라가 옆 과목을 따라가지 않는다."""
    cands, tfidf = setup_courses()
    when = ts(2026, 10, 1)
    files = [
        BatchFile("DM_강의02-술어논리.pdf", "술어 논리", when, "2학기/이산"),
        BatchFile("DM_강의03-증명방법.pdf", "증명", when, "2학기/이산"),
        BatchFile("IMG_1.jpg", "", ts(2026, 10, 20), "2학기/OS/사진"),
        BatchFile("IMG_2.jpg", "", ts(2026, 10, 21), "2학기/OS/사진"),
    ]
    *_, a, b = classify_batch(files, cands, tfidf)
    assert a.course_id is None and b.course_id is None
    # 같은 과목 폴더 안의 하위 폴더끼리는 빌려 온다(깊이 2 이상)
    files[2:] = [BatchFile("IMG_1.jpg", "", ts(2026, 10, 20), "2학기/이산/사진")]
    assert classify_batch(files, cands, tfidf)[2].course_id == by_name(cands, "이산수학").id


def test_week_titles_with_separators_and_hw_numbers_are_generic() -> None:
    os_course = course("운영체제 04분반", items=[ItemRef("Week_03", 3), ItemRef("HW3", 3)])
    other = course("데이터베이스 05분반")
    tf = TfIdf({str(os_course.id): os_course.profile_text, str(other.id): other.profile_text})
    assert classify("week_03.pdf", "", ts(2026, 10, 1), [os_course, other], tf).course_id is None
    assert classify("IMG_0001.jpg", "", ts(2026, 10, 1), [os_course, other], tf, folder="Week_03").course_id is None
    assert classify("hw3.pdf", "", ts(2026, 10, 1), [os_course, other], tf).course_id is None


def test_week_range_folder_is_not_week_one_and_item_week_wins() -> None:
    cands, tfidf = setup_courses()
    s = classify("DM_강의03-증명방법.pdf", "", ts(2026, 10, 20), cands, tfidf, folder="중간고사 범위(1~7주차)/5주차")
    assert s.week_no == 3 and s.week_reason == "eClass 항목 'DM_강의03-증명방법'의 주차"
    t = classify("이산수학 필기.pdf", "", ts(2026, 10, 20), cands, tfidf, folder="중간고사 범위(1~7주차)")
    assert t.week_reason is None or not t.week_reason.startswith("폴더")


# --- eClass 제출물(11/15) -------------------------------------------------------


def test_same_size_as_a_submission_points_to_that_course_and_week() -> None:
    from app.domain.classify import SubmissionRef

    cands, tfidf = setup_courses()
    ml = by_name(cands, "머신러닝")
    ml.submissions = [SubmissionRef("제안서_최종.pdf", 48_213, AssignmentRef("프로젝트 제안서 제출", ts(2026, 10, 2, 14)))]
    s = classify("내 제안서.pdf", "", ts(2026, 11, 1), cands, tfidf, size=48_213)
    assert s.course_id == ml.id
    assert "eClass 과제 '프로젝트 제안서 제출'에 제출한 파일 '제안서_최종.pdf'와 크기·형식이 같음" in s.reasons
    assert s.week_reason is not None and s.week_reason.startswith("과제 '프로젝트 제안서 제출' 마감일 기준")
    # 확장자가 다르거나 작은 파일(우연히 같은 크기)은 쓰지 않는다
    assert classify("내 제안서.docx", "", ts(2026, 11, 1), cands, tfidf, size=48_213).course_id is None
    ml.submissions = [SubmissionRef("main.c", 2_048, None)]
    assert classify("stack.c", "", ts(2026, 11, 1), cands, tfidf, size=2_048).course_id is None


def test_nul_characters_are_removed_from_extracted_text() -> None:
    out = extract_text("a.txt", "hello world".encode("utf-16"))
    assert "\x00" not in out.text


# --- 이전에 넣어 둔 내 파일(11/19, 후보 24) ---------------------------------------


def test_name_skeleton_keeps_series_names_and_drops_generic_ones() -> None:
    from app.domain.classify import name_skeleton

    assert name_skeleton("Lab3_clustering.ipynb") == name_skeleton("lab05-clustering.pdf") == "lab# clustering"
    assert name_skeleton("이산수학 3주차 필기.pdf") == "이산수학 #주차 필기"
    # 숫자가 없거나, 흔한 말과 번호뿐이거나, 카메라·캡처 이름이면 꼴로 보지 않는다
    for name in ("report_final.docx", "HW3.pdf", "3주차.pdf", "과제 1.hwp", "Q1.png", "IMG_0001.jpg", "스크린샷 2026-09-16 101010.png",
                 "KakaoTalk_20260916_101010.jpg"):
        assert name_skeleton(name) is None, name


def test_unclassified_file_follows_my_earlier_file_made_near_it() -> None:
    """같은 요청 밖, 이미 과목에 넣어 둔 내 파일과 수정 시각이 가까우면 그 과목으로 넣는다."""
    from app.domain.classify import PriorFile

    cands, tfidf = setup_courses()
    dm, ml = by_name(cands, "이산수학"), by_name(cands, "머신러닝")
    prior = [
        PriorFile("DM_강의03-증명방법.pdf", ts(2026, 9, 16, 10, 0), dm.id),
        PriorFile("DM_강의04-집합.pdf", ts(2026, 9, 16, 10, 10), dm.id),
        PriorFile("data.csv", ts(2026, 9, 20), ml.id),
    ]
    files = [BatchFile("IMG_0001.jpg", "", ts(2026, 9, 16, 10, 25)), BatchFile("IMG_0002.jpg", "", ts(2026, 9, 18))]
    near, far = classify_batch(files, cands, tfidf, prior)
    assert near.course_id == dm.id and near.confidence == 0.4
    assert near.reasons == ["수정 시각이 15분 차이인 내 파일 'DM_강의04-집합.pdf' 등 2개이(가) 이산수학 01분반에 있어 함께 넣었습니다"]
    assert near.week_reason == "파일 날짜 기준 학기 3주차"
    assert far.course_id is None  # 가까운 파일이 없다
    # 근거 없이 혼자 올리면 그대로 분류 안 함
    assert classify_batch(files[:1], cands, tfidf).pop().course_id is None
    # 가까운 파일이 하나뿐이면 쓰지 않는다(dev 실측: 같은 학기 다른 과목 파일이 3분 차이로 있었다)
    assert classify_batch(files[:1], cands, tfidf, prior[1:]).pop().course_id is None


def test_earlier_file_with_the_same_name_shape_points_to_its_course() -> None:
    from app.domain.classify import PriorFile

    cands, tfidf = setup_courses()
    ml = by_name(cands, "머신러닝")
    prior = [PriorFile("Lab3_clustering.ipynb", ts(2026, 9, 10), ml.id), PriorFile("Lab4_clustering.ipynb", None, ml.id)]
    [s] = classify_batch([BatchFile("Lab5_clustering.ipynb", "", ts(2026, 10, 30))], cands, tfidf, prior)
    assert s.course_id == ml.id
    assert s.reasons == ["이름 꼴이 같은 내 파일 'Lab3_clustering.ipynb' 등 2개이(가) 머신러닝프로젝트 01분반에 있어 함께 넣었습니다"]


def test_earlier_files_pointing_to_different_courses_are_not_used() -> None:
    from app.domain.classify import PriorFile

    cands, tfidf = setup_courses()
    dm, ml, cg = by_name(cands, "이산수학"), by_name(cands, "머신러닝"), by_name(cands, "컴퓨터그래픽스")
    photo = BatchFile("IMG_0001.jpg", "", ts(2026, 9, 16, 10, 0))
    # 가까운 파일이 두 과목에 있다
    two = [
        PriorFile("a.pdf", ts(2026, 9, 16, 9, 50), dm.id),
        PriorFile("a2.pdf", ts(2026, 9, 16, 9, 55), dm.id),
        PriorFile("b.pdf", ts(2026, 9, 16, 10, 5), ml.id),
    ]
    assert classify_batch([photo], cands, tfidf, two)[0].course_id is None
    # 이름 꼴과 수정 시각이 서로 다른 과목을 가리킨다
    lab = BatchFile("Lab5_clustering.ipynb", "", ts(2026, 9, 16, 10, 0))
    split = [
        PriorFile("Lab3_clustering.ipynb", ts(2026, 9, 1), ml.id),
        PriorFile("c.pdf", ts(2026, 9, 16, 10, 10), cg.id),
        PriorFile("d.pdf", ts(2026, 9, 16, 10, 20), cg.id),
    ]
    assert classify_batch([lab], cands, tfidf, split)[0].course_id is None
    assert classify_batch([lab], cands, tfidf, split[:2])[0].course_id == ml.id  # 가까운 파일 하나는 근거가 아니라 꼴만 남는다
    # 후보에 없는 과목(종료되어 빠진 과목 등)을 가리키는 이전 파일은 쓰지 않는다
    gone_id = uuid.uuid4()
    gone = [PriorFile("a.pdf", ts(2026, 9, 16, 9, 50), gone_id), PriorFile("b.pdf", ts(2026, 9, 16, 9, 55), gone_id)]
    assert classify_batch([photo], cands, tfidf, gone)[0].course_id is None


def test_earlier_files_do_not_override_a_placement_or_the_batch_context() -> None:
    """이전 파일 근거는 이번 요청에서 분류 못 한 파일에만 쓴다(이미 넣은 파일·묶음으로 넣은 파일은 그대로)."""
    from app.domain.classify import PriorFile

    cands, tfidf = setup_courses()
    dm, cg = by_name(cands, "이산수학"), by_name(cands, "컴퓨터그래픽스")
    prior = [PriorFile("x.pdf", ts(2026, 9, 16, 10, 0), cg.id), PriorFile("y.pdf", ts(2026, 9, 16, 10, 1), cg.id)]
    files = [BatchFile("이산수학_3주차_필기.pdf", "", ts(2026, 9, 16, 10, 0)), BatchFile("Q1.png", "", ts(2026, 9, 16, 10, 5))]
    named, photo = classify_batch(files, cands, tfidf, prior)
    assert named.course_id == dm.id and photo.course_id == dm.id
    assert "같이 올린 파일" in photo.reasons[0]


# --- 이전 파일 근거 검토 반영(11/19 검토 14·15) -----------------------------------


def test_name_skeleton_ignores_copy_numbers_and_subject_neutral_words() -> None:
    """브라우저가 붙이는 ' (1)'은 번호가 아니고, 과목과 무관한 말만 남는 꼴은 과목 근거가 못 된다."""
    from app.domain.classify import name_skeleton

    for name in ("download (1).pdf", "다운로드 (1).pdf", "file (2).pdf", "Chapter 3.pdf", "연습문제 3.pdf",
                 "3장 연습문제.pdf", "교재 3장.pdf", "회의록 3.docx", "슬라이드3.pdf", "note 3.pdf", "sample 2.pdf",
                 "data1.csv", "main (1).py", "output (1).csv", "3주차 필기.pdf"):
        assert name_skeleton(name) is None, name
    # 끝 번호만 지우고 연작 번호는 남긴다
    assert name_skeleton("Lab3_clustering (1).ipynb") == name_skeleton("Lab3_clustering.ipynb") == "lab# clustering"
    assert name_skeleton("이산수학 3주차 필기 (2).pdf") == "이산수학 #주차 필기"


def test_one_earlier_file_with_the_same_shape_counts_only_in_that_course_term() -> None:
    """이름 꼴 근거: 같은 꼴 파일이 2개 이상이거나, 그 과목 학기에 만든 새 파일일 때만 쓴다."""
    from app.domain.classify import PriorFile

    cands, tfidf = setup_courses()
    ml = by_name(cands, "머신러닝")  # 2026년 2학기
    one = [PriorFile("Lab3_clustering.ipynb", ts(2025, 3, 10), ml.id)]
    spring = BatchFile("Lab5_clustering.ipynb", "", ts(2026, 4, 10))  # 머신러닝 학기 밖
    fall = BatchFile("Lab5_clustering.ipynb", "", ts(2026, 10, 30))
    assert classify_batch([spring], cands, tfidf, one)[0].course_id is None
    [s] = classify_batch([fall], cands, tfidf, one)
    assert s.course_id == ml.id
    assert s.reasons == ["이름 꼴이 같은 내 파일 'Lab3_clustering.ipynb'이(가) 머신러닝프로젝트 01분반에 있어 함께 넣었습니다"]
    two = [*one, PriorFile("Lab4_clustering.ipynb", ts(2025, 3, 17), ml.id)]
    assert classify_batch([spring], cands, tfidf, two)[0].course_id == ml.id
    # 검토에서 찾은 경우: 흔한 이름은 몇 학기 전 파일 하나로 과목을 정하지 않는다
    for old, new in [("연습문제 1.pdf", "연습문제 2.pdf"), ("download (1).pdf", "download (2).pdf"),
                     ("Chapter 3.pdf", "Chapter 7.pdf"), ("data1.csv", "data2.csv"), ("main (1).py", "main (2).py")]:
        prior = [PriorFile(old, ts(2025, 3, 10), ml.id)]
        assert classify_batch([BatchFile(new, "", ts(2026, 9, 16))], cands, tfidf, prior)[0].course_id is None, new


def test_untrusted_and_dropped_course_files_still_count_as_a_split() -> None:
    """신뢰하지 못한 파일과 후보 밖 과목 파일은 넣는 근거로는 안 쓰지만, 과목이 갈렸다는 근거로는 쓴다."""
    from app.domain.classify import PriorFile

    cands, tfidf = setup_courses()
    dm, ml = by_name(cands, "이산수학"), by_name(cands, "머신러닝")
    photo = BatchFile("IMG_1234.jpg", "", ts(2026, 9, 16, 13, 0))
    trusted = [PriorFile("a1.pdf", ts(2026, 9, 16, 12, 50), dm.id), PriorFile("a2.pdf", ts(2026, 9, 16, 13, 10), dm.id)]
    assert classify_batch([photo], cands, tfidf, trusted)[0].course_id == dm.id
    # 확신이 낮게 자동 분류된 다른 과목 파일이 더 가까이 있다
    shaky = [PriorFile(f"b{n}.pdf", ts(2026, 9, 16, 13, n), ml.id, trusted=False) for n in (1, 2, 3)]
    assert classify_batch([photo], cands, tfidf, trusted + shaky)[0].course_id is None
    # 후보에서 빠진 과목(종료 과목 등)의 파일도 마찬가지
    gone = [PriorFile("c1.pdf", ts(2026, 9, 16, 13, 5), uuid.uuid4())]
    assert classify_batch([photo], cands, tfidf, trusted + gone)[0].course_id is None
    # 신뢰하지 못한 파일만으로는 넣지 않는다(같은 과목이어도)
    assert classify_batch([photo], cands, tfidf, shaky)[0].course_id is None
    # 이름 꼴도 같다: 신뢰하지 못한 다른 과목 파일이 같은 꼴이면 넣지 않는다
    lab = BatchFile("Lab5_clustering.ipynb", "", ts(2026, 10, 30))
    shape = [PriorFile("Lab3_clustering.ipynb", ts(2026, 9, 10), ml.id), PriorFile("Lab4_clustering.ipynb", None, ml.id)]
    assert classify_batch([lab], cands, tfidf, shape)[0].course_id == ml.id
    other = PriorFile("Lab2_clustering.ipynb", None, dm.id, trusted=False)
    assert classify_batch([lab], cands, tfidf, [*shape, other])[0].course_id is None


def test_load_prior_files_marks_untrusted_files_instead_of_dropping_them(session, user) -> None:  # type: ignore[no-untyped-def]
    from app.domain.classify import load_prior_files
    from app.domain.models import ClassificationEvent, ClassificationMethod, Course, File, FileOrigin, Source

    a = Course(user_id=user.id, source=Source.MANUAL, name="과목 A")
    b = Course(user_id=user.id, source=Source.MANUAL, name="과목 B")
    session.add_all([a, b])
    session.flush()

    def upload(name: str, course: Course, minute: int) -> File:
        f = File(user_id=user.id, origin=FileOrigin.USER_UPLOAD, filename=name, course_id=course.id,
                 modified_at=ts(2026, 9, 16, 13, minute))
        session.add(f)
        session.flush()
        return f

    upload("a1.pdf", a, 0)  # 과목 카드에 직접 놓음(분류 기록 없음)
    confident = upload("a2.pdf", a, 10)
    shaky = upload("b1.pdf", b, 2)
    fixed = upload("b2.pdf", b, 3)
    session.add_all([
        ClassificationEvent(user_id=user.id, file_id=confident.id, suggested_course_id=a.id,
                            method=ClassificationMethod.RULE_SIMILARITY, confidence=0.8),
        ClassificationEvent(user_id=user.id, file_id=shaky.id, suggested_course_id=b.id,
                            method=ClassificationMethod.RULE_SIMILARITY, confidence=0.3),
        ClassificationEvent(user_id=user.id, file_id=fixed.id, suggested_course_id=a.id, final_course_id=b.id,
                            method=ClassificationMethod.RULE_SIMILARITY, confidence=0.3, decided_at=ts(2026, 9, 17)),
    ])
    session.commit()
    prior = load_prior_files(session, user.id, [BatchFile("IMG_1234.jpg", "", ts(2026, 9, 16, 13, 1))])
    assert {p.filename: p.trusted for p in prior} == {"a1.pdf": True, "a2.pdf": True, "b1.pdf": False, "b2.pdf": True}
