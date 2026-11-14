# frontend — 다모아 웹 화면 (자체 구현)

Vite + React + TypeScript. 라우팅은 react-router-dom, 서버 데이터는 @tanstack/react-query, 스타일은 plain CSS.

```bash
npm install      # 처음 한 번
npm run dev      # http://localhost:5173 (백엔드 uvicorn이 127.0.0.1:8000에 떠 있어야 /api가 동작)
npm run build    # 타입 검사 + 배포용 빌드(dist/)
npm run lint     # oxlint
```

- `/api` 요청은 개발 서버가 `http://127.0.0.1:8000`으로 프록시합니다(`vite.config.ts`).
- 구조: `src/api/`(백엔드 호출), `src/pages/`(화면), `src/App.tsx`(메뉴·라우트).
- 새 npm 패키지를 추가하면 루트 `LICENSES.md`에 라이선스를 기록하세요(MIT·Apache-2.0 등 허용 라이선스만).
