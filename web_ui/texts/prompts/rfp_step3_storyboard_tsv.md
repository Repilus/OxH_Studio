이제 마지막 STEP 3를 진행해 줘.
마찬가지로 엑셀 파일로 만들지 말고, 화면 코드블록(```tsv) 안에 탭(Tab)으로 구분된 형식으로 [스토리보드_생성] 매핑표만 깔끔하게 출력해 줘. (거버닝 메시지 등 부가 열은 절대 추가하지 마!)

[필수 출력 규칙]
1. 첫 줄 헤더(7열): Slide_No	Section_Path	RFP_Req_ID	RFP_Req_Summary	Slide_Title	Layout_Code	Mapped_IDs
2. Slide_No는 표지를 제외하고 P-002부터 순서대로 부여할 것
3. 발주처의 고유 표현·뉘앙스는 신규 코드 생성 대신 Slide_Title(슬라이드 제목)에 적극 반영할 것
4. Layout_Code 분할 수와 Mapped_IDs 코드 개수를 100% 일치시킬 것!
   - BENTO-1-ARCH (1개), BENTO-1-DETAIL (1개), BENTO-2-SPLIT (2개), BENTO-3-SPLIT (3개), BENTO-6-GRID (6개)
   - TABLE-COMPLIANCE (Mapped_IDs 칸 비움), TABLE-HR (HR-* 코드 쉼표 나열), TABLE-REF (REF-* 코드 쉼표 나열)