/**
 * seed 깨우기 — GitHub 예약이 늦거나 빠질 때, 구글이 정시에 손 실행(workflow_dispatch)으로 깨운다.
 * ① guard.yml: guard 가 '빠진 일'을 판단해서 다시 걸기 때문에 정해진 시각(SLOTS)에 부르기만 한다.
 * ② 텔레그램·13F 수집·보고서 발송(PERIODIC): GitHub 의 자동 실행이 한 번도 안 돌아서(12-04 확인) 여기서 직접 정시에 건다.
 *    같은 일이 겹쳐 걸려도 각 워크플로의 concurrency 가 한 번에 하나만 돌리므로 안전하다. 주문·돈과 무관.
 *
 * 토큰은 이 코드에 쓰지 않는다. Apps Script ▸ 프로젝트 설정 ▸ 스크립트 속성에 GITHUB_TOKEN 으로만 둔다.
 */
var OWNER = 'seedling-lab';
var REPO = 'seed';
var WORKFLOW = 'guard.yml';
var REF = 'main';
// 한국 시각. guard 의 판단 창(국내 수집 21:25~, 준비 23:30~, 미국 06:30~, 합본 평일 07:48~·토 08:14~, 발송 08:39~)에 맞춤
var SLOTS = ['20:45', '21:15', '21:30', '21:55', '22:45', '23:35', '23:50', '00:50', '06:30', '06:50', '07:50', '08:15', '08:45', '09:30'];
// 정기 수집: wf = 워크플로 파일, hours = 한국 시각의 시(생략하면 매시), min = 분
// days = 한국 요일(1 월 ~ 7 일, 생략하면 매일). 보고서: 평일 08:24, 토 08:59 (12-06 추가 — GitHub 예약이 6시간 늦게 돈 일이 있어서)
//   report.yml 은 입력 없이 걸면 오늘 날짜 발송이고, 이미 보냈거나 07시 전이거나 휴장이면 스스로 건너뛴다.
var PERIODIC = [
  { wf: 'telegram.yml', min: 20 },
  { wf: 'sec13f.yml', hours: [2, 8, 14, 20], min: 35 },
  { wf: 'report.yml', days: [1, 2, 3, 4, 5], hours: [8], min: 24 },
  { wf: 'report.yml', days: [6], hours: [8], min: 59 }
];
var WINDOW_MIN = 15; // 시각이 지난 뒤 이 분 안에 깨운다(트리거가 몇 분 늦어도 한 번은 잡힘)

function kstNow_() {
  var t = Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyyy-MM-dd HH:mm').split(' ');
  var hm = t[1].split(':');
  var dow = parseInt(Utilities.formatDate(new Date(), 'Asia/Seoul', 'u'), 10); // 1 월 ~ 7 일
  return { day: t[0], min: parseInt(hm[0], 10) * 60 + parseInt(hm[1], 10), text: t[1], dow: dow };
}

function dispatch_(dry) {
  return dispatchWf_(WORKFLOW, { dry: dry ? 'true' : 'false' });
}

function dispatchWf_(wf, inputs) {
  var token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) { throw new Error('스크립트 속성에 GITHUB_TOKEN 이 없습니다'); }
  var url = 'https://api.github.com/repos/' + OWNER + '/' + REPO + '/actions/workflows/' + wf + '/dispatches';
  var res = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    headers: {
      Authorization: 'Bearer ' + token,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'seed-wake'
    },
    payload: JSON.stringify(inputs ? { ref: REF, inputs: inputs } : { ref: REF }),
    muteHttpExceptions: true
  });
  return res.getResponseCode(); // 성공 = 204
}

/** 10분마다 도는 함수: 깨울 시각이면 guard 를 부른다 */
function tick() {
  var now = kstNow_();
  var props = PropertiesService.getScriptProperties();
  for (var i = 0; i < SLOTS.length; i++) {
    var s = SLOTS[i].split(':');
    var at = parseInt(s[0], 10) * 60 + parseInt(s[1], 10);
    var diff = now.min - at;
    if (diff < 0 || diff >= WINDOW_MIN) { continue; }
    var key = 'done_' + now.day + '_' + SLOTS[i];
    if (props.getProperty(key)) { continue; }
    var code = dispatch_(false);
    props.setProperty(key, String(code));
    Logger.log(now.day + ' ' + SLOTS[i] + ' guard 깨움 → ' + code);
    if (code !== 204) { alert_('guard 깨우기 실패(' + code + ') ' + now.day + ' ' + SLOTS[i]); }
  }
  periodic_(now, props);
  cleanup_(props, now.day);
}

/** 정기 작업(텔레그램·13F 수집, 보고서 발송)을 정시에 건다 */
function periodic_(now, props) {
  for (var j = 0; j < PERIODIC.length; j++) {
    var job = PERIODIC[j];
    if (job.days && job.days.indexOf(now.dow) < 0) { continue; }
    var hours = job.hours || [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23];
    for (var k = 0; k < hours.length; k++) {
      var diff = now.min - (hours[k] * 60 + job.min);
      if (diff < 0 || diff >= WINDOW_MIN) { continue; }
      var key = 'done_' + now.day + '_' + job.wf + '_' + hours[k] + '_' + job.min;
      if (props.getProperty(key)) { continue; }
      var code = dispatchWf_(job.wf, null);
      props.setProperty(key, String(code));
      Logger.log(now.day + ' ' + hours[k] + ':' + job.min + ' ' + job.wf + ' → ' + code);
      if (code !== 204) { alert_(job.wf + ' 깨우기 실패(' + code + ') ' + now.day + ' ' + hours[k] + '시'); }
    }
  }
}

/** 옛 기록 지우기(오늘 것만 남김) */
function cleanup_(props, day) {
  var all = props.getProperties();
  for (var k in all) {
    if (k.indexOf('done_') === 0 && k.indexOf('done_' + day) !== 0) { props.deleteProperty(k); }
  }
}

function alert_(msg) {
  try { MailApp.sendEmail(Session.getActiveUser().getEmail(), '[seed] ' + msg, msg); } catch (e) { Logger.log(msg); }
}

/** 처음 한 번 실행: 10분마다 tick 이 돌게 예약 */
function setup() {
  var ts = ScriptApp.getProjectTriggers();
  for (var i = 0; i < ts.length; i++) { ScriptApp.deleteTrigger(ts[i]); }
  ScriptApp.newTrigger('tick').timeBased().everyMinutes(10).create();
  Logger.log('예약 완료: 10분마다 tick');
}

/** 연결 시험: guard 를 '판단만(dry)'으로 한 번 부른다. 204 면 성공 */
function test() {
  Logger.log('결과 코드: ' + dispatch_(true));
}

/** 연결 시험(정기 수집): 텔레그램 수집을 지금 한 번 건다. 204 면 성공 */
function testPeriodic() {
  Logger.log('결과 코드: ' + dispatchWf_('telegram.yml', null));
}
