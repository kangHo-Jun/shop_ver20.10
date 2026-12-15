# 영림 주문 자동등록 (중앙 Mac)

로그인한 중앙 Mac 사용자 계정의 LaunchAgent는 한국시간 월~금 08:00~16:00, 토요일 08:00~12:00에 10분 간격으로 실행된다. 운영 종료 시각의 조회를 포함한다. 일요일과 한국 공휴일은 건너뛴다. Mac의 시스템 시간대는 Asia/Seoul로 설정한다. Mac이 잠들거나 로그아웃한 동안의 접수는 다음 운영 실행에서 전체 접수 목록을 다시 읽는다.

운영 진입점은 mac_orders.py다. 같은 Python으로 mac_orders.py --check를 실행하면 ERP 전송 없이 시트 접수와 거래처 매칭을 확인할 수 있다. deploy/make_mac_schedule.py로 LaunchAgent plist를 생성한다. 필요한 Mac Python 패키지는 holidays, beautifulsoup4, keyring, openpyxl, 기존 Sheet Hub의 Google 인증 패키지다. 기존 ERP_자동입력 모듈과 Mac 키체인을 사용한다.

운영 결과와 중복방지 DB는 사용자 Library/Application Support/DaesanYoungrimOrders에 있다. latest.json은 마지막 처리 결과이고 check.json은 미리보기 결과다. orders.sqlite의 저장확인필요는 주문번호를 확인하기 전 재전송하지 않는 상태다. Ai확인대기는 저장된 주문만 다시 확인한다. DB를 삭제하면 전송 이력을 잃는다. 인증·조회에 실패한 경우 error.log 및 latest.json을 확인한다.
