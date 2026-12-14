const levels = [
  ['어디에서 문제가 시작됐을까?', '관련된 작업과 서비스의 소속, 연결, 수명 주기를 한 공간에서 살펴봅니다.'],
  ['어느 범위까지 영향을 받을까?', '함께 관리하고 격리하는 작업의 경계를 확인합니다. 다른 Cell의 작업은 따로 살펴봅니다.'],
  ['어느 대상이 느려졌을까?', '이 Cell에 연결된 서비스, 실행기, 자원 가운데 조사할 대상을 고릅니다.'],
  ['이 관측값을 지금 믿어도 될까?', '해당 Node의 상태와 기능을 확인합니다. 재시작 전의 값이라면 새 관측이 필요합니다.']
];
const buttons = Array.from(document.querySelectorAll('#choices button'));
buttons.forEach((button,i) => button.addEventListener('click', () => {
  buttons.forEach(b => b.setAttribute('aria-pressed', String(b === button)));
  document.getElementById('question').textContent = levels[i][0];
  document.getElementById('answer').textContent = levels[i][1];
}));
