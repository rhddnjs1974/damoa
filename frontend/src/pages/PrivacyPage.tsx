import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { resetAnalytics } from '../analytics.ts'
import { agreePrivacy, getPrivacyInfo, logout, type Me, type PrivacyInfo } from '../api/client.ts'

// 개인정보 처리 안내(11/20 6번 묶음, 후보 5). 실제 코드가 하는 것만 적는다.
// 본문을 바꾸면 서버의 판 번호(backend/app/domain/services/privacy.py PRIVACY_VERSION)를 올리고 docs/privacy.md도 같이 고친다.
// 판을 올리면 모든 사용자가 다음 로그인 때 동의 화면(PrivacyGate)을 다시 본다.

const NO_CONTACT = '외부 참가자를 받기 전에 적습니다'

function dateText(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  return y && m && d ? `${y}년 ${m}월 ${d}일` : iso
}

export function PrivacyNotice({ info }: { info: PrivacyInfo }) {
  return (
    <div className="privacy-notice">
      <dl className="privacy-meta">
        <div>
          <dt>운영 주체</dt>
          <dd>{info.operator}</dd>
        </div>
        <div>
          <dt>문의 연락처</dt>
          <dd>{info.contact ?? NO_CONTACT}</dd>
        </div>
        <div>
          <dt>안내 판</dt>
          <dd>{info.version}</dd>
        </div>
      </dl>

      <h2>1. 모으는 것</h2>
      <ul className="consent-list">
        <li>계정: 이메일, 화면에 보일 이름, 비밀번호(되돌릴 수 없는 해시로만 저장), 가입 구분(팀원·파일럿 참가자), 이 안내에 동의한 시각과 판</li>
        <li>
          eClass에서 가져온 것(팀원만, 본인이 eClass 액세스 토큰을 넣었을 때): 학기·과목, 주차 구성과 강의 자료 목록, 과제(제목·설명·마감),
          내 제출 상태와 점수, 제출물 첨부의 본문(글자), eClass 일정·공지(제목·시각·링크). 토큰은 암호화해서 저장합니다. eClass에는
          읽기만 하고 아무것도 쓰지 않습니다. 파일럿 참가자는 eClass를 연결하지 않습니다
        </li>
        <li>
          직접 올리거나 적은 것: 올린 파일과 그 파일에서 뽑은 본문, 과목·주차 분류, 포트폴리오(수상·자격증·어학 점수, 증빙 파일·사진,
          프로젝트), 직접 넣은 달력 일정, AI 도구로 만든 결과물과 문제 풀이 기록
        </li>
        <li>
          PC 로컬 폴더(쓸 때만): 고른 폴더 안 파일의 이름·경로·크기·수정 시각·지문과 본문 앞부분을 정리 후보 계산에 보냅니다. 서버는
          후보를 계산하는 데만 쓰고 저장하지 않으며, 올리기를 승인한 파일만 저장합니다. 고른 폴더와 넘긴 파일의 지문은 이 브라우저에만
          기억합니다
        </li>
        <li>검색어와 검색 결과를 눌렀는지(검색 성공률·걸린 시간 측정)</li>
        <li>
          AI에 보낸 자료: AI 기능을 쓸 때 고른 자료의 본문. 보낸 글과 받은 답의 원문은 기록하지 않고 기능 이름·글자 양(토큰 수)·비용만
          남깁니다. 만든 결과물은 내 자료로 저장합니다
        </li>
        <li>의견 글: 의견 보내기로 직접 쓴 글(다모아 팀 관리자가 읽습니다)</li>
        <li>요금 안내 반응: 요금 안내에 고른 답</li>
        <li>
          사용 기록: 다모아를 쓴 날, 쓴 기능의 종류, 자동 분류를 고쳤는지, eClass 동기화로 받은 개수, 파일을 지운 개수 같은 기록. 로그인
          상태를 지키는 쿠키 하나를 씁니다
        </li>
      </ul>

      <h2>2. 쓰는 곳</h2>
      <ul className="consent-list">
        <li>자료 정리·검색·AI 학습 도구 같은 다모아 기능을 제공하는 데</li>
        <li>
          캡스톤디자인 평가 지표(자료 재사용률, 자동 분류 수정률, 검색 성공률, AI 비용 등)를 내는 데. 지표 화면은 관리자만 보고, 서비스
          전체를 합친 수와 비율만 보입니다(사람별 목록·이름·이메일·검색어는 보이지 않음)
        </li>
        <li>의견 글과 요금 안내 반응은 다모아를 고치는 데</li>
      </ul>

      <h2>3. 보내는 곳</h2>
      <ul className="consent-list">
        <li>Anthropic(미국): Claude API. AI 기능을 쓸 때 고른 자료의 본문을 보냅니다</li>
        <li>Vercel(미국): 다모아 서버 실행(미국 클리블랜드 지역)과 올린 파일 저장(Vercel Blob)</li>
        <li>Neon(미국): 데이터베이스(미국 동부 지역)</li>
        <li>
          Amplitude(미국 회사, EU 지역 서버): 설정에서 사용 통계 보내기에 동의한 경우에만. 연 화면과 쓴 기능의 종류, 다모아 사용자
          번호(이메일·이름 아님), 브라우저·운영체제 정보를 보냅니다(자세한 것은 설정의 사용 통계 칸). 파일 이름·내용, 검색어는 보내지 않습니다
          {info.analytics_enabled ? '' : '(지금 이 서버에는 받을 곳이 설정돼 있지 않아 보내지 않습니다)'}
        </li>
      </ul>

      <h2>4. 보관과 지우기</h2>
      <ul className="consent-list">
        <li>파일럿 참가자의 데이터는 {dateText(info.pilot_delete_date)}에 모두 지웁니다(계정·올린 파일 포함)</li>
        <li>팀원 계정은 탈퇴할 때까지 둡니다</li>
        <li>
          탈퇴하면 계정, 올린 파일, 파일 저장소의 실물을 바로 지웁니다. 저장소 실물을 바로 지우지 못하면 하루 1회 자동 정리가 지웁니다
        </li>
        <li>
          지표용 기록(사용 기록, AI 비용 기록, 검색 성공 여부, 자동 분류 수정 기록, 동기화 개수)은 지표 계산을 위해 사람 번호를 비워
          남깁니다. 검색어는 이때 함께 비웁니다
        </li>
        <li>지운 데이터도 데이터베이스 회사(Neon)의 복구용 기록에는 그 회사가 정한 기간 동안 남을 수 있습니다</li>
        <li>포트폴리오에서 공개로 켠 항목은 공개 주소를 아는 누구나 볼 수 있습니다. 끄면 바로 보이지 않습니다</li>
      </ul>

      <h2>5. 내가 할 수 있는 것</h2>
      <ul className="consent-list">
        <li>보기·고치기: 다모아 화면에서 직접 봅니다. 파일은 설정의 저장 공간에서 하나씩 지울 수 있습니다</li>
        <li>eClass에서 가져온 데이터만 지우기: 설정에서. 내가 올린 파일은 남고 과목 연결만 풀립니다</li>
        <li>탈퇴: 설정의 '탈퇴하고 내 데이터 지우기'(비밀번호와 확인 문구를 넣습니다)</li>
        <li>사용 통계 동의 철회: 설정에서 언제든</li>
        <li>비밀번호를 잊었을 때: 로그인 화면의 '비밀번호를 잊었어요'. 다모아 팀 관리자에게 재설정 코드를 받아 넣습니다</li>
        <li>그 밖의 문의: {info.contact ?? NO_CONTACT}</li>
      </ul>
    </div>
  )
}

function usePrivacyInfo() {
  return useQuery({ queryKey: ['privacy'], queryFn: getPrivacyInfo, staleTime: 5 * 60_000 })
}

// 로그인 없이 여는 안내 화면(/privacy). 가입 화면의 동의 체크에서 링크로 연다
function PrivacyPage() {
  const info = usePrivacyInfo()
  return (
    <div className="privacy-page">
      <div className="privacy-card">
        <Link to="/" className="brand">
          <span className="brand-mark">D</span>
          <span className="brand-name">다모아</span>
          <span className="brand-sub">DAMOA</span>
        </Link>
        <h1>개인정보 처리 안내</h1>
        {info.isPending && <p className="muted">불러오는 중…</p>}
        {info.error && <p className="status status-error">{info.error.message}</p>}
        {info.data && <PrivacyNotice info={info.data} />}
        <p>
          <Link to="/">다모아로 돌아가기</Link>
        </p>
      </div>
    </div>
  )
}

// 로그인 뒤 막는 동의 화면: 아직 동의하지 않았거나 안내 판이 바뀐 사용자. 동의하면 기록하고, 아니면 로그아웃만 할 수 있다
export function PrivacyGate({ me }: { me: Me }) {
  const queryClient = useQueryClient()
  const info = usePrivacyInfo()
  const agree = useMutation({
    mutationFn: (version: string) => agreePrivacy(version),
    onSuccess: (next) => queryClient.setQueryData(['me'], next),
  })
  const out = useMutation({
    mutationFn: logout,
    onSuccess: () => {
      resetAnalytics()
      queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== 'me' })
      queryClient.setQueryData(['me'], null)
    },
  })
  return (
    <div className="privacy-page">
      <section className="privacy-card" aria-labelledby="privacy-gate-title">
        <h1 id="privacy-gate-title">개인정보 처리 안내에 동의해 주세요</h1>
        <p className="muted">
          {me.display_name}님, 다모아를 계속 쓰려면 아래 안내를 읽고 동의해야 합니다. 처음 보는 안내이거나 안내가 바뀌어 다시 묻습니다.
          동의하지 않으면 로그아웃만 할 수 있습니다.
        </p>
        {info.isPending && <p className="muted">불러오는 중…</p>}
        {info.error && <p className="status status-error">{info.error.message}</p>}
        {info.data && <PrivacyNotice info={info.data} />}
        {agree.error && <p className="status status-error">{agree.error.message}</p>}
        {out.error && <p className="status status-error">{out.error.message}</p>}
        <div className="consent-actions">
          <button
            type="button"
            className="primary"
            disabled={!info.data || agree.isPending}
            onClick={() => info.data && agree.mutate(info.data.version)}
          >
            동의하고 계속
          </button>
          <button type="button" disabled={out.isPending} onClick={() => out.mutate()}>
            로그아웃
          </button>
        </div>
      </section>
    </div>
  )
}

export default PrivacyPage
