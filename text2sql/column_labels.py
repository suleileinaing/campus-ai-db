"""DB 에 원래 있는 열 이름 → 화면 표 머리글에 쓸 한국어 이름.

표 머리글은 이 순서로 정한다(web/server.py):
  1) 이 대응표(DB 열 그대로 SELECT 한 경우, 사람이 확인한 이름)
  2) 모델이 답변에 적은 LABELS 줄(SUM·비율처럼 SQL 에서 새로 만든 열)
  3) answer.column_label 의 단어 사전(둘 다 없을 때)
'name'·'code'·'title' 처럼 표마다 뜻이 다른 열은 GENERIC 에 넣어, 모델이 LABELS 로 더 구체적인 이름
(예: '교수 이름')을 주면 그쪽을 쓴다.
"""
from __future__ import annotations

DB_COLUMN_KO: dict[str, str] = {
    # 학생·학과
    "student_id": "학번", "admission_year": "입학연도", "track": "트랙", "status": "상태",
    "extra_track_type": "다전공 유형", "extra_track_name": "다전공 이름", "has_track": "트랙 여부",
    "department_id": "학과 번호", "college": "단과대학", "campus": "캠퍼스", "current_name": "현재 이름",
    "display_name": "표시 이름", "name": "이름",
    # 과목·개설강좌
    "course_code": "과목 코드", "course_name": "과목명", "section": "분반", "offering_id": "강좌 번호",
    "year": "연도", "semester": "학기", "credits": "학점", "capacity": "정원", "title": "제목",
    "code": "코드", "english_type": "영어강의 여부", "delivery_mode": "수업 방식",
    "schedule_status": "시간표 상태", "schedule_note": "시간표 비고", "class_type_note": "수업 유형 비고",
    "class_types_json": "수업 유형", "abeek_applicable": "공학인증 적용", "industry_required": "산학 필수",
    "course_homepage": "강의 홈페이지", "course_notices": "강의 공지",
    # 이수구분
    "category_id": "이수구분 번호", "category_code": "이수구분 코드", "category_name": "이수구분",
    "offering_category_id": "강좌 이수구분 번호",
    # 수강 이력
    "enrollment_id": "수강 번호", "grade": "성적", "is_retake": "재수강 여부", "retaken": "재수강으로 대체됨",
    # 교수
    "professor_id": "교수 번호", "professor_code": "교수 코드", "email": "이메일", "office": "연구실",
    "professor_office": "교수 연구실", "personal_homepage": "개인 홈페이지", "consultation_time": "상담 시간",
    # 시간표
    "class_time_id": "수업시간 번호", "time_slot_id": "교시 번호", "day": "요일", "start_time": "시작 시간",
    "end_time": "종료 시간", "room_code": "강의실", "date_range": "기간",
    # 선수과목
    "prerequisite_id": "선수과목 번호", "target_course_code": "대상 과목 코드",
    "prerequisite_course_code": "선수과목 코드", "prerequisite_name": "선수과목명",
    "prerequisite_type": "선수 구분", "prerequisite_group": "선수과목 그룹", "minimum_grade_code": "최소 성적",
    "cohort_start": "적용 시작 학번", "cohort_end": "적용 끝 학번",
    # 졸업요건
    "requirement_id": "졸업요건 번호", "requirement_code": "요건 코드", "requirement_name": "요건 이름",
    "requirement_category_id": "요건 이수구분 번호", "requirement_course_id": "요건 과목 번호",
    "requirement_other_id": "기타 요건 번호", "fulfillment_option_id": "충족 방법 번호",
    "total_credits": "졸업 총학점", "total_general_credits": "교양 총학점", "min_credits": "최소 학점",
    "min_areas": "최소 영역 수", "per_area_min_credits": "영역당 최소 학점",
    "minimum_required_count": "최소 필요 수", "condition": "조건", "target_type": "대상 유형",
    "target_year": "대상 학번", "target_other_id": "대상 기타 요건 번호",
    "general_requirement_id": "교양요건 번호", "general_requirement_category_id": "교양 영역 번호",
    # 강의계획서
    "syllabus_id": "강의계획서 번호", "overview": "개요", "objectives": "수업 목표",
    "teaching_methods_json": "수업 방법", "teaching_method_note": "수업 방법 비고",
    "operation_modes": "운영 방식", "operation_note": "운영 비고", "additional_materials": "추가 자료",
    "midterm_percentage": "중간고사 비율(%)", "midterm_detail": "중간고사 내용",
    "final_exam_percentage": "기말고사 비율(%)", "final_exam_detail": "기말고사 내용",
    "assignment_percentage": "과제 비율(%)", "assignment_detail": "과제 내용", "assignments": "과제",
    "presentation_percentage": "발표 비율(%)", "presentation_detail": "발표 내용",
    "attendance_percentage": "출석 비율(%)", "attendance_detail": "출석 내용",
    "other_percentage": "기타 비율(%)", "other_detail": "기타 내용",
    "weekly_plan_id": "주차 계획 번호", "week": "주차", "topic_content": "주제", "other_weekly_content": "기타 주차 내용",
    "method": "방법", "content": "내용", "chunk_id": "본문 조각 번호",
    # 교재
    "textbook_id": "교재 번호", "sequence": "순서", "author": "저자", "publisher": "출판사",
    "publication_year": "출판연도", "isbn": "ISBN",
    # 출처·기타
    "source_document": "출처 문서", "source_note": "출처 비고", "source_url": "출처 링크",
    "source_syllabus_id": "출처 강의계획서 번호", "extracted_at_utc": "수집 시각", "note": "비고",
    "type": "유형", "detail_json": "상세", "metadata": "메타데이터", "embedding": "임베딩",
}

# 표마다 뜻이 달라서, 모델이 LABELS 로 더 구체적인 이름을 주면 그쪽을 쓰는 열
GENERIC = {"name", "code", "title", "type", "status", "note", "content", "method", "condition",
           "display_name", "current_name", "detail_json", "metadata", "sequence"}
