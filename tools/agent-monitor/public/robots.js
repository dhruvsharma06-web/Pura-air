// Hand-drawn SVG robots. Local coordinates: origin at body centre, feet near y=50, head top near y=-58.
// Status styling comes from CSS classes on the root <g> (s-working, s-waiting, s-done, s-error, s-stale).

const FRAME = `
  <ellipse class="r-shadow" cx="0" cy="58" rx="26" ry="5"/>
  <g class="legs">
    <rect class="r-body2" x="-16" y="28" width="12" height="22" rx="5"/>
    <rect class="r-body2" x="4" y="28" width="12" height="22" rx="5"/>
    <rect class="r-body" x="-20" y="46" width="18" height="9" rx="4.5"/>
    <rect class="r-body" x="2" y="46" width="18" height="9" rx="4.5"/>
  </g>`;

const BODY = `<rect class="r-body" x="-25" y="-8" width="50" height="42" rx="13"/>
  <rect class="r-body2" x="-25" y="22" width="50" height="12" rx="6" opacity=".55"/>
  <rect class="r-body2" x="-6" y="-15" width="12" height="9" rx="3"/>`;

const HEAD = (extra = '') => `
  <g class="head">
    <circle class="r-body2" cx="-31" cy="-35" r="5"/><circle class="r-body2" cx="31" cy="-35" r="5"/>
    <rect class="r-body" x="-30" y="-60" width="60" height="47" rx="19"/>
    <rect class="r-visor" x="-23" y="-52" width="46" height="28" rx="13"/>
    <rect class="eye eye-l" x="-15" y="-44" width="9" height="13" rx="4.5"/>
    <rect class="eye eye-r" x="6" y="-44" width="9" height="13" rx="4.5"/>
    <rect class="r-mouth" x="-7" y="-20" width="14" height="2.6" rx="1.3"/>
    ${extra}
  </g>`;

const ARM = (side, hand = '') => {
  const s = side === 'l' ? -1 : 1;
  return `<g class="arm arm-${side}" style="transform-origin:${s * 25}px -2px">
    <path class="r-limb" d="M ${s * 25} -2 Q ${s * 38} 8 ${s * 33} 24" />
    <circle class="r-body" cx="${s * 33}" cy="25" r="5.5"/>${hand}
  </g>`;
};

const ANT = (x = 0) => `<line class="r-limb thin" x1="${x}" y1="-60" x2="${x}" y2="-70"/><circle class="ant" cx="${x}" cy="-73" r="4"/>`;

const ROLES = {
  coder: () => `${FRAME}${ARM('l')}${ARM('r')}${BODY}
    <rect class="r-visor" x="-17" y="2" width="34" height="22" rx="5"/>
    <rect class="acc-soft" x="-12" y="7" width="14" height="2.6" rx="1.3"/>
    <rect class="acc" x="-7" y="12" width="20" height="2.6" rx="1.3"/>
    <rect class="acc-soft" x="-12" y="17" width="9" height="2.6" rx="1.3"/>
    ${HEAD(`<path class="r-limb" d="M -30 -34 Q -30 -64 0 -64 Q 30 -64 30 -34" fill="none"/><rect class="r-body2" x="-37" y="-40" width="8" height="14" rx="4"/><path class="r-limb thin" d="M -34 -27 Q -36 -12 -22 -10" fill="none"/>`)}${ANT()}`,

  backend: () => `${FRAME}${ARM('l')}${ARM('r')}${BODY}
    <rect class="r-visor" x="-19" y="-3" width="38" height="33" rx="5"/>
    ${[0, 1, 2].map((i) => `<rect class="slot" x="-15" y="${1 + i * 10}" width="30" height="7" rx="2"/><circle class="led led-${i}" cx="9" cy="${4.5 + i * 10}" r="1.7"/><rect class="acc-soft" x="-12" y="${3.7 + i * 10}" width="12" height="1.6" rx=".8"/>`).join('')}
    ${HEAD()}${ANT(-14)}${ANT(14)}`,

  data: () => `${FRAME}${ARM('l')}${ARM('r')}${BODY}
    <rect class="r-visor" x="-19" y="-3" width="38" height="33" rx="5"/>
    <rect class="bar b1" x="-14" y="16" width="6" height="10" rx="1.5"/>
    <rect class="bar b2" x="-5" y="9" width="6" height="17" rx="1.5"/>
    <rect class="bar b3" x="4" y="13" width="6" height="13" rx="1.5"/>
    <rect class="bar b4" x="13" y="3" width="3" height="0" rx="1"/>
    <path class="acc-line" d="M -15 12 L -5 6 L 4 10 L 15 0" fill="none"/>
    <line class="r-limb thin" x1="0" y1="-60" x2="0" y2="-68"/>
    <path class="r-body2" d="M -14 -66 A 14 14 0 0 1 14 -66 Z"/><circle class="ant" cx="0" cy="-67" r="3"/>
    ${HEAD()}`,

  reviewer: () => `${FRAME}${ARM('l')}${ARM('r', `<g class="prop"><line class="r-limb" x1="33" y1="25" x2="45" y2="6"/><circle class="lens" cx="49" cy="-3" r="11"/><path class="glint" d="M 43 -7 A 7 7 0 0 1 49 -11" fill="none"/></g>`)}${BODY}
    <rect class="r-visor" x="-17" y="2" width="34" height="22" rx="5"/>
    <rect class="acc-soft" x="-12" y="7" width="24" height="2.4" rx="1.2"/><rect class="acc-soft" x="-12" y="12" width="17" height="2.4" rx="1.2"/>
    <path class="acc-line" d="M -12 19 l 3 3 l 6 -6" fill="none"/>
    ${HEAD(`<circle class="monocle" cx="10.500" cy="-37.500" r="11"/>`)}${ANT()}`,

  tester: () => `${FRAME}${ARM('l', `<g class="prop"><rect class="clip" x="-52" y="9" width="22" height="28" rx="3"/><rect class="r-body2" x="-45" y="6" width="8" height="5" rx="2"/><path class="acc-line" d="M -47 19 l 3 3 l 6 -6" fill="none"/><rect class="acc-soft" x="-47" y="27" width="13" height="2" rx="1"/></g>`)}${ARM('r')}${BODY}
    <rect class="r-visor" x="-17" y="2" width="34" height="22" rx="5"/>
    <circle class="acc-fill" cx="0" cy="13" r="6"/><path class="chk" d="M -3 13 l 2.500 2.500 l 4.500 -5" fill="none"/>
    ${HEAD(`<path class="r-body2" d="M -31 -48 Q -30 -68 0 -68 Q 30 -68 31 -48 Z"/><rect class="r-body2" x="-35" y="-50" width="70" height="6" rx="3"/><rect class="acc-soft" x="-3" y="-66" width="6" height="14" rx="2"/>`)}`,

  designer: () => `${FRAME}${ARM('l')}${ARM('r', `<g class="prop"><line class="r-limb" x1="33" y1="25" x2="46" y2="-4"/><path class="tip" d="M 44 -2 L 48 -17 L 51 -3 Z"/><circle class="acc-fill" cx="54" cy="-20" r="3"/></g>`)}${BODY}
    <rect class="r-visor" x="-17" y="2" width="34" height="22" rx="5"/>
    <circle class="acc-fill" cx="-8" cy="13" r="4"/><circle class="dab2" cx="2" cy="10" r="3.500"/><circle class="dab3" cx="10" cy="16" r="3"/>
    ${HEAD(`<ellipse class="r-body2" cx="3" cy="-62" rx="26" ry="9" transform="rotate(-8 3 -62)"/><circle class="r-body2" cx="-6" cy="-72" r="3"/>`)}`,

  docs: () => `${FRAME}${ARM('l')}${ARM('r', `<g class="prop"><rect class="book" x="26" y="13" width="18" height="22" rx="2.500"/><line class="acc-line" x1="35" y1="14" x2="35" y2="34"/></g>`)}${BODY}
    <rect class="r-visor" x="-17" y="2" width="34" height="22" rx="5"/>
    <rect class="acc-soft" x="-12" y="7" width="24" height="2.4" rx="1.2"/><rect class="acc-soft" x="-12" y="12" width="24" height="2.4" rx="1.2"/><rect class="acc" x="-12" y="17" width="14" height="2.4" rx="1.2"/>
    ${HEAD(`<circle class="lens" cx="-10" cy="-38" r="10"/><circle class="lens" cx="10" cy="-38" r="10"/>`)}
    <line class="r-limb thin" x1="0" y1="-60" x2="0" y2="-74"/><path class="acc-fill" d="M 0 -74 L 14 -70 L 0 -66 Z"/>`,

  lead: () => `${FRAME}<circle class="r-body" cx="-27" cy="-4" r="10"/><circle class="r-body" cx="27" cy="-4" r="10"/>${ARM('l')}${ARM('r')}${BODY}
    <circle class="r-visor" cx="0" cy="13" r="14"/><circle class="core-ring" cx="0" cy="13" r="10"/><circle class="core" cx="0" cy="13" r="5"/>
    ${HEAD(`<path class="r-body2" d="M -30 -50 Q 0 -66 30 -50" fill="none" stroke-width="3"/>`)}
    <line class="r-limb thin" x1="-12" y1="-60" x2="-18" y2="-70"/><circle class="ant" cx="-19" cy="-73" r="3.500"/>
    <line class="r-limb thin" x1="0" y1="-60" x2="0" y2="-74"/><circle class="ant" cx="0" cy="-78" r="4.500"/>
    <line class="r-limb thin" x1="12" y1="-60" x2="18" y2="-70"/><circle class="ant" cx="19" cy="-73" r="3.500"/>`,
};

const BADGES = `
  <g class="badge badge-done"><circle cx="30" cy="-58" r="10"/><path d="M 25 -58 l 3.500 3.500 l 7 -7.500" fill="none"/></g>
  <g class="badge badge-err"><circle cx="30" cy="-58" r="10"/><path d="M 30 -63 v 6.500 M 30 -52.500 v .1" fill="none"/></g>`;

export function robotMarkup(role) {
  const draw = ROLES[role] || ROLES.coder;
  return `<g class="robot role-${role}">${draw()}${BADGES}</g>`;
}

// the robot is ~ 90 units wide, 140 tall (head top -78 .. feet 58)
export const ROBOT_BOX = { w: 100, top: -80, bottom: 60 };
