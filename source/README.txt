HWPX 편집기 - 소스 폴더

[실행]
  상위 폴더의 "HWPX 편집기.exe" 를 실행하면 됩니다. (이 폴더가 없어도 exe 하나로 동작)

[파일]
  app.py           데스크톱 앱 실행부 (창, 열기/저장/PDF 대화상자, 파일 연결)
  server.py        내장 웹 서버 (화면과 문서 처리 사이를 이어 줌, PDF 변환)
  hwpx_model.py    HWPX 읽기/쓰기 (글자/문단 모양, 표, 그림, 쪽 설정)
  hwp5.py          구형 .hwp(HWP 5.x) 읽어서 HWPX로 바꾸기
  blank.py         새 빈 문서 틀
  index.html       편집 화면 (툴바, 편집기)
  app.ico          앱 아이콘 (make_icon.py로 다시 그릴 수 있음)
  version_info.txt exe 파일 정보
  build.py         exe 다시 만들기
  start.bat        exe 없이 브라우저용 웹 서버로 실행 (http://127.0.0.1:8000)

[exe 다시 만들기]
  py build.py
  -> 상위 폴더의 "HWPX 편집기.exe" 가 새로 만들어집니다.
     빌드 도구와 중간 파일은 %LOCALAPPDATA%\HWPXEditor-build 에 생깁니다 (지워도 됨).
