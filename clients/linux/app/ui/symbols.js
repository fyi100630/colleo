"use strict";
// Icons in the manner of the Mac app's, drawn for Colleo: the same names, sizes and weights as the Swift code uses.
// A shape is measured in hundredths of the font size, around its middle: [width, height, parts].
// A fourth value draws it that much smaller in the same place.
// A part is ["fill" | "softfill" | "line" | "flat" | "cut" | "cutfill", path, how much thinner or thicker a line than the weight says].

const WEIGHTS = { regular: 8.4, medium: 10, semibold: 12, bold: 14, heavy: 16 };
const circle = (x, y, r) => `M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0Z`;
const box = (x, y, w, t, r) => `M${x + r} ${y}h${w - 2 * r}a${r} ${r} 0 0 1 ${r} ${r}v${t - 2 * r}a${r} ${r} 0 0 1 ${-r} ${r}h${2 * r - w}a${r} ${r} 0 0 1 ${-r} ${-r}v${2 * r - t}a${r} ${r} 0 0 1 ${r} ${-r}Z`;
const STAR = (x, y, r) => `M${x} ${y - r}C${x + .1 * r} ${y - .3 * r} ${x + .3 * r} ${y - .1 * r} ${x + r} ${y}C${x + .3 * r} ${y + .1 * r} ${x + .1 * r} ${y + .3 * r} ${x} ${y + r}C${x - .1 * r} ${y + .3 * r} ${x - .3 * r} ${y + .1 * r} ${x - r} ${y}C${x - .3 * r} ${y - .1 * r} ${x - .1 * r} ${y - .3 * r} ${x} ${y - r}Z`;
const ROUND = .88;
const TICK = "M-24 3L-8 21L24-22", SHIELD = "M0-50L36-37Q42-34 42-28V12C42 30 24 41 0 50C-24 41-42 30-42 12V-28Q-42-34-36-37Z";
const HANDSET = "M-31-46C-25-51-20-49-16-43L-7-29C-4-24-5-20-9-16L-14-11C-17-8-16-5-14-1C-8 9 1 18 11 24C15 26 18 26 21 23L26 18C30 14 34 13 39 17L51 26C56 30 57 35 53 40C45 51 33 55 20 50C-10 39-39 10-49-18C-54-30-45-39-31-46Z";
const LOCK = [["fill", box(-32, -8, 64, 52, 11)], ["line", "M-20-10V-24C-20-52 20-52 20-24V-10", 1.1]];
const PERSON = (x, y, k) => circle(x, y - 24 * k, 17 * k) + `M${x - 33 * k} ${y + 29 * k}C${x - 33 * k} ${y - 8 * k} ${x + 33 * k} ${y - 8 * k} ${x + 33 * k} ${y + 29 * k}Q${x + 33 * k} ${y + 36 * k} ${x + 25 * k} ${y + 36 * k}H${x - 25 * k}Q${x - 33 * k} ${y + 36 * k} ${x - 33 * k} ${y + 29 * k}Z`;
const BUBBLE = "M-34-46H34Q52-46 52-28V12Q52 30 34 30H-4L-24 48Q-28 51-28 45V30H-34Q-52 30-52 12V-28Q-52-46-34-46Z";
const FINGERS = "M-24 6V-38C-24-49-8-49-8-38V-46C-8-58 8-58 8-46V-40C8-51 24-51 24-40V-28C24-38 39-38 39-28V14C39 42 22 60-2 60C-22 60-31 50-38 36L-55 6C-60-5-47-12-39-4L-30 8Q-24 14-24 6Z";
const POINTER = "M-28-52L-28 34L-9 17L3 45Q6 50 12 48L17 46Q22 43 20 38L8 11L34 9Z";

const SYMBOLS = {
  checkmark: [92, 88, [["line", "M-36 6L-12 34L36-34", 1.02]]],
  xmark: [84, 84, [["line", "M-33-33L33 33M33-33L-33 33"]]],
  plus: [92, 92, [["line", "M0-40V40M-40 0H40"]]],
  "chevron.right": [58, 92, [["line", "M-17-37L18 0L-17 37"]]], "chevron.left": [58, 92, [["line", "M17-37L-18 0L17 37"]]],
  "chevron.down": [96, 60, [["line", "M-38-17L0 19L38-17"]]], "chevron.up": [96, 60, [["line", "M-38 17L0-19L38 17"]]],
  "chevron.up.chevron.down": [66, 104, [["line", "M-23-20L0-42L23-20M-23 20L0 42L23 20"]]],
  "arrow.right": [104, 84, [["line", "M-45 0H43M12-32L44 0L12 32"]]], "arrow.up": [84, 104, [["line", "M0 45V-43M-32-12L0-44L32-12"]]],
  "arrow.counterclockwise": [104, 112, [["line", "M-37 8A37 37 0 1 0 0-29H-14M3-49L-18-28L3-7", .95]]],
  "arrow.up.right.square": [108, 108, [["line", box(-46, -46, 92, 92, 17) + "M-16 17L17-16M-9-18H18V9", .92]]],
  circle: [118, 118, [["line", circle(0, 0, 52)]], ROUND],
  "checkmark.circle.fill": [118, 118, [["fill", circle(0, 0, 58)], ["cut", TICK, 1.08]], ROUND],
  "minus.circle": [118, 118, [["line", circle(0, 0, 52) + "M-24 0H24"]], ROUND], "xmark.circle": [118, 118, [["line", circle(0, 0, 52) + "M-18-18L18 18M18-18L-18 18"]], ROUND],
  "info.circle": [118, 118, [["line", circle(0, 0, 52) + "M-9-7H1V25M-12 26H14", .95], ["fill", circle(-1, -26, 7.5)]], ROUND],
  "exclamationmark.circle.fill": [118, 118, [["fill", circle(0, 0, 58)], ["cut", "M0-28V5M0 26.500V27", 1.15]], ROUND],
  "exclamationmark.triangle.fill": [124, 112, [["fill", "M-9-46Q0-56 9-46L49 32Q55 43 43 43H-43Q-55 43-49 32Z"], ["cut", "M0-21V5M0 22V22.500", .9]]],
  "triangle.fill": [120, 108, [["fill", "M-9-46Q0-56 9-46L49 32Q55 43 43 43H-43Q-55 43-49 32Z"]]],
  "arrowtriangle.right.fill": [84, 84, [["fill", "M-29-32Q-29-42-19-37L36-6Q43 0 36 6L-19 37Q-29 42-29 32Z"]]],
  "play.fill": [90, 92, [["fill", "M-34-37Q-34-48-23-43L39-7Q46 0 39 7L-23 43Q-34 48-34 37Z"]]],
  "pause.fill": [80, 86, [["fill", box(-31, -39, 21, 78, 6) + box(10, -39, 21, 78, 6)]]],
  "stop.fill": [84, 84, [["fill", box(-36, -36, 72, 72, 13)]]],
  mic: [82, 122, [["line", box(-16, -54, 32, 68, 16) + "M-33-4C-33 40 33 40 33-4M0 30V52M-19 53H19", .92]]],
  "mic.fill": [82, 122, [["fill", box(-20, -54, 40, 70, 20)], ["line", "M-33-4C-33 37 33 37 33-4M0 28V47M-18 49H18", .92]]],
  "mic.slash.fill": [104, 122, [["fill", box(-20, -58, 40, 76, 20)], ["line", "M-33-4C-33 40 33 40 33-4M0 30V52M-19 53H19", .92], ["cut", "M-39-43L47 43", 1.2], ["line", "M-44-38L42 48", .95]]],
  magnifyingglass: [106, 106, [["line", circle(-9, -9, 34) + "M17 17L43 43"]]],
  "slider.horizontal.3": [116, 100, [["line", "M-47-31H9M29-31H47M-47 0H-29M-9 0H47M-47 31H9M29 31H47" + circle(19, -31, 10) + circle(-19, 0, 10) + circle(19, 31, 10), .92]]],
  sparkles: [116, 126, [["fill", STAR(6, 17, 40) + STAR(-28, -17, 20) + STAR(-4, -44, 13)]]],
  shield: [108, 130, [["line", "M0-46L34-34Q38-32 38-28V12C38 27 22 37 0 46C-22 37-38 27-38 12V-28Q-38-32-34-34Z", .95]]],
  "checkmark.shield.fill": [108, 130, [["fill", SHIELD], ["cut", "M-18 2L-5 15L18-15", .95]]],
  "lock.shield.fill": [108, 130, [["fill", SHIELD], ["cutfill", box(-19, -6, 38, 31, 6)], ["cut", "M-11-7V-15C-11-31 11-31 11-15V-7", .62]]],
  "lock.fill": [74, 100, LOCK],
  "person.2": [146, 108, [["line", "M-16-19A15 17.500 0 1 1-46-19A15 17.500 0 1 1-16-19ZM43-24A18 21 0 1 1 7-24A18 21 0 1 1 43-24ZM-14 36C-14 19 5 11 25 11C45 11 64 19 64 36Q64 41 59 41H-9Q-14 41-14 36ZM-24 41H-60Q-65 41-65 36C-64 20-48 12-31 12Q-21 12-14 15", .8]]],
  "person.3.fill": [172, 96, [["fill", PERSON(-48, 6, .82) + PERSON(48, 6, .82)], ["cut", PERSON(0, 4, 1.02), 1.5], ["fill", PERSON(0, 4, 1.02)]]],
  "ipad.and.iphone": [146, 116, [["softfill", box(-58, -41, 106, 82, 10)], ["cutfill", box(16, -26, 52, 76, 12)], ["softfill", box(25, -17, 34, 58, 7)], ["line", "M48-31Q48-41 38-41H-48Q-58-41-58-31V31Q-58 41-48 41H13M-22 28H12", .8], ["line", box(25, -17, 34, 58, 7) + "M37-7H47M37 32H47", .8]]],
  ipad: [100, 120, [["softfill", box(-37, -50, 74, 100, 12)], ["line", box(-37, -50, 74, 100, 12) + "M-14 40H14", .9]]], "ipad.landscape": [128, 100, [["line", box(-57, -40, 114, 80, 13) + "M-12 30H12", .9]]],
  iphone: [80, 120, [["softfill", box(-27, -46, 54, 92, 12)], ["line", box(-27, -46, 54, 92, 12) + "M-9-35H9M-10 36H10", .92]]],
  shippingbox: [112, 112, [["line", "M0-49L44-28V26L0 48L-44 26V-28ZM-44-28L0-7L44-28M0-7V48M-23-38L21-17", .9]]],
  globe: [118, 118, [["line", circle(0, 0, 46) + "M0-46C-30-27-30 27 0 46M0-46C30-27 30 27 0 46M0-46V46M-46 0H46M-37-27C-20-15 20-15 37-27M-37 27C-20 15 20 15 37 27", .74]]],
  brain: [146, 126, [["line", "M-63-5C-63-17-56-27-46-30C-44-42-32-49-19-45C-12-55 6-56 14-45C29-46 38-38 39-26C54-24 64-12 62 2C62 14 61 28 57 42C54 53 40 54 35 43C32 35 28 30 20 27C10 30-2 29-10 24C-26 25-38 24-48 20C-58 14-63 5-63-5ZM-46-30C-44-20-36-14-28-16M-20-44C-27-38-27-32-23-26M7-26C9-16 6-6-2-8C-6-10-11-10-15-5M-6-8C-4 6-6 18-14 24M41-24C41-10 36-2 26 3C16 8 11 18 16 27M33 13C42 17 53 13 59 4", .76]]],
  "display.2": [170, 112, [["softfill", box(-76, -47, 112, 76, 9)], ["cutfill", box(-14, -30, 98, 70, 14)], ["softfill", box(-6, -22, 82, 54, 9)], ["line", "M36-32V-38Q36-47 27-47H-67Q-76-47-76-38V20Q-76 29-67 29H-14", .88], ["line", box(-6, -22, 82, 54, 9), .88], ["fill", "M-32 32H-6V40Q1 43 0 49H-38Q-39 43-32 40ZM22 34H48V41Q54 44 53 49H17Q16 44 22 41Z"]]],
  desktopcomputer: [124, 112, [["line", box(-54, -49, 108, 76, 12) + "M-53 8H53M-17 48H17M-11 28L-14 47M11 28L14 47", .88]]],
  display: [124, 112, [["line", box(-54, -47, 108, 74, 12) + "M-20 47H20M0 28V46", .88]]],
  command: [110, 110, [["line", "M-15-15H15V15H-15ZM-15-15H-28A13 13 0 1 1-15-28ZM15-15V-28A13 13 0 1 1 28-15ZM15 15H28A13 13 0 1 1 15 28ZM-15 15V28A13 13 0 1 1-28 15Z", .92]]],
  "hand.tap.fill": [112, 134, [["fill", "M-29-30C-31-38-20-42-17-35L-5-1C-6-9-5-14 0-15C6-16 10-10 12-4C11-11 13-15 18-15C24-16 28-10 30-5C29-11 31-14 36-14C42-14 45-6 47 6C52 33 40 52 16 55C0 57-10 50-19 37L-34 17C-39 9-29 3-23 10L-11 24Z"], ["line", "M-38-13C-52-36-34-54-20-54C-6-54 4-44 2-28", .62]]],
  "hand.raised.fill": [116, 128, [["fill", box(-39, -39, 14.5, 60, 7) + box(-22.5, -51, 14.5, 66, 7) + box(-6.5, -56, 14.5, 70, 7) + box(9.5, -51, 14.5, 66, 7)], ["fill", "M-39-6H24V12Q27 8 30 0L33-8Q38-16 44-13Q50-10 47-2L36 32C30 48 16 55 0 55C-23 55-39 40-39 14Z"]]],
  "rectangle.dashed.badge.record": [142, 116, [["flat", "M-42-47H-49Q-63-47-63-33V-26M-35-47H-14M-7-47H15M22-47H29Q43-47 43-33V-26M-63-19V5M-63 13V20Q-63 34-49 34H-42M-35 34H-14M-7 34H12M43-19V-9", .88], ["fill", circle(43, 23, 25)], ["cut", circle(43, 23, 18), .42]]],
  "eye.slash.fill": [136, 104, [["fill", "M0-38C32-38 54-16 61-3Q62 0 61 3C54 16 32 38 0 38C-32 38-54 16-61 3Q-62 0-61-3C-54-16-32-38 0-38Z"], ["cutfill", circle(0, 0, 23)], ["fill", circle(0, 0, 12)], ["cut", "M-38-46L46 38", 1.3], ["line", "M-44-41L41 44", .95]]],
  "speaker.wave.2.fill": [130, 104, [["fill", "M-62-9Q-62-21-50-21H-36L-12-43Q-2-50-2-38V38Q-2 50-12 43L-36 21H-50Q-62 21-62 9Z"], ["line", "M21-17C32-7 32 7 21 17M42-34C60-14 60 14 42 34", .68]]],
  waveform: [116, 110, [["line", "M-42-9V9M-25-28V28M-8.300-48V48M8.300-22V22M25-37V37M42-13V13", .85]]],
  cloud: [140, 104, [["line", "M-34 34C-62 34-62-3-38-6C-37-37 9-47 25-14C62-20 66 34 32 34Z", .8]]],
  "phone.fill": [116, 116, [["fill", HANDSET]]],
  "phone.down.fill": [140, 70, [["fill", "M-62 7C-65-10-35-26 0-26C35-26 65-10 62 7L60 18Q58 27 48 25L31 21Q23 19 23 11V3Q0-5-23 3V11Q-23 19-31 21L-48 25Q-58 27-60 18Z"]]],
  "list.bullet.clipboard": [100, 126, [["line", "M-19-46H-29Q-42-46-42-33V44Q-42 57-29 57H29Q42 57 42 44V-33Q42-46 29-46H19M-7-14H22M-7 9H22M-7 32H22", .9], ["fill", "M-20-41V-47Q-20-53-13-53H-9C-9-64 9-64 9-53H13Q20-53 20-47V-41Q20-36 14-36H-14Q-20-36-20-41ZM-29-14a6 6 0 1 0 12 0a6 6 0 1 0-12 0ZM-29 9a6 6 0 1 0 12 0a6 6 0 1 0-12 0ZM-29 32a6 6 0 1 0 12 0a6 6 0 1 0-12 0Z"]]],
  cursorarrow: [80, 116, [["fill", POINTER]]],
  "cursorarrow.motionlines": [124, 120, [["fill", "M-50-44V28Q-49 35-43 29L-32 17L-19 47Q-16 53-10 51L-6 49Q-1 46-3 40L-17 11H2Q11 10 5 4L-41-45Q-49-51-50-44Z"], ["line", "M-26-41H3M-11-27H18M4-12H31M19 2H46", .72]]],
  pencil: [104, 104, [["fill", "M-40 34L23-31L33-20L-31 43L-42 47Q-47 48-45 43ZM28-36L32-40Q36-44 40-40L42-38Q46-34 42-29L38-25Z"]]],
  "checkmark.seal.fill": [124, 124, [["fill", "M0-56L14-45L32-46L39-29L54-20L49-2L55 15L41 27L36 44L18 45L4 56L-11 47L-29 48L-37 32L-53 23L-50 5L-57-12L-43-24L-38-41L-20-43Z"], ["cut", TICK, .95]], ROUND],
  questionmark: [70, 104, [["line", "M-20-22C-20-50 24-50 24-22C24-4 1-4 1 14"], ["fill", circle(1, 36, 7.5)]]],
  "questionmark.circle": [118, 118, [["line", circle(0, 0, 52) + "M-13-12C-13-32 17-32 17-12C17 0 1 0 1 11", .9], ["fill", circle(1, 28, 5.500)]], ROUND],
  terminal: [124, 100, [["line", box(-54, -41, 108, 82, 13) + "M-32-16L-16-3L-32 10M-8 12H14", .85]]],
  trash: [104, 122, [["line", "M-45-34H45M-36-34L-31 44Q-30 55-19 55H19Q30 55 31 44L36-34M-17-36V-44Q-17-54-7-54H7Q17-54 17-44V-36M0-15V37M-16-15L-14 37M16-15L14 37", .86]]],
  lightbulb: [90, 128, [["line", "M-17 27C-18 11-37 2-37-22C-37-68 37-68 37-22C37 2 18 11 17 27ZM-16 41H16M-9 55H9", .92]]],
  "line.3.horizontal": [108, 74, [["line", "M-45-26H45M-45 0H45M-45 26H45"]]],
  "bubble.left": [116, 108, [["line", BUBBLE]]],
  "text.bubble.fill": [116, 108, [["fill", "M-36-50H36Q56-50 56-30V14Q56 34 36 34H-2L-24 53Q-32 57-32 48V34H-36Q-56 34-56 14V-30Q-56-50-36-50Z"], ["cut", "M-30-25H30M-30-7H30M-30 11H4", .85]]],
  "bubble.left.and.text.bubble.right.fill": [156, 124, [["fill", "M-46-52H14Q29-52 31-39H4Q-21-39-21-14V22L-34 38Q-42 43-42 34V24H-46Q-64 24-64 6V-34Q-64-52-46-52Z"], ["fill", "M2-32H49Q66-32 66-15V15Q66 32 49 32H46V43Q45 52 37 47L21 32H2Q-15 32-15 15V-15Q-15-32 2-32Z"], ["cut", "M10-7H40M10 9H32", .66]]],
  "dot.radiowaves.left.and.right": [140, 96, [["fill", circle(0, 0, 11)], ["line", "M-21-22C-32-9-32 9-21 22M21-22C32-9 32 9 21 22M-41-38C-61-16-61 16-41 38M41-38C61-16 61 16 41 38", .92]]],
  "gauge.with.dots.needle.67percent": [118, 118, [["line", circle(0, 0, 52) + "M3 6L21-21", .92], ["fill", circle(0, 9, 9) + circle(-31, 6, 5) + circle(-23, -19, 5) + circle(0, -31, 5) + circle(31, 6, 5)]], ROUND],
  "doc.richtext": [96, 124, [["line", "M-38-41Q-38-55-24-55H5L38-22V41Q38 55 24 55H-24Q-38 55-38 41ZM5-54V-30Q5-21 14-21H37M-20 25H20M-20 39H20M-20 9L-10-4L-2 5L6-3L20 9", .84]]],
  "doc.on.doc": [112, 128, [["line", "M-19 27H-32Q-44 27-44 15V-46Q-44-58-32-58H-6L17-35M-19-15Q-19-27-7-27H16L45 2V44Q45 57 33 57H-7Q-19 57-19 44ZM16-26V-8Q16 2 26 2H44", .84]]],
  paperclip: [104, 116, [["line", "M46-6L-3 43A29 29 0 0 1-44 2L7-49A20 20 0 0 1 35-21L-15 29A10.500 10.500 0 0 1-30 14L15-31", .94]]],
  film: [128, 104, [["line", box(-55, -43, 110, 86, 12) + "M-31-43V43M31-43V43M-31 0H31M-55-21H-31M-55 0H-31M-55 21H-31M31-21H55M31 0H55M31 21H55", .8]]],
  photo: [128, 104, [["line", box(-55, -43, 110, 86, 13) + "M-54 27L-24-1L3 25L22 8L54 36", .84], ["fill", circle(21, -17, 10)]]],
  "macwindow.on.rectangle": [142, 122, [["line", "M32-33V-35Q32-47 18-47H-43Q-57-47-57-33V6Q-57 20-44 20H-41", .95], ["line", box(-32, -25, 89, 68, 14), .95], ["fill", circle(-14, -6, 5) + circle(1, -6, 5) + circle(15, -6, 5)]]],
  square: [104, 104, [["line", box(-41, -41, 82, 82, 11), .8]]], "checkmark.square.fill": [104, 104, [["fill", box(-45, -45, 90, 90, 12)], ["cut", "M-20 3L-5 19L22-20", .72]]],
  bolt: [92, 126, [["line", "M17-51L-32 10H6L-15 53L34-6H-3Z", .62]]], lock: [92, 122, [["line", box(-31, -7, 62, 51, 7), .78], ["line", "M-21-9V-24C-21-53 21-53 21-24V-9", .78]]],
  "hand.raised": [116, 128, [["line", "M-35 8V-29Q-35-36-28-36Q-21-36-21-29V-2M-21-2V-40Q-21-47-14-47Q-7-47-7-40V-3M-7-3V-45Q-7-52 0-52Q7-52 7-45V-3M7-3V-40Q7-47 14-47Q22-47 22-40V9Q24 10 26 5L31-7Q35-13 40-11Q45-9 43-2L33 30C28 45 14 51 0 51C-20 51-35 38-35 14V8", .64]]],
  "circle.dotted.circle": [118, 118, [["fill", circle(0, 0, 21)], ["dots", circle(0, 0, 52), 1.1]], ROUND], "circle.dotted": [118, 118, [["dots", circle(0, 0, 52), 1.1]], ROUND],
};

let cuts = 0;
// size and weight as in `.font(.system(size:weight:))`.
function sym(name, size, weight = "regular", cls = "") {
  const [w, t, parts, k_ = 1] = SYMBOLS[name], thick = WEIGHTS[weight] / k_, e = document.createElementNS(NS, "svg"), id = `cut${++cuts}`;
  const set_ = (n, o) => { for (const [k, v] of Object.entries(o)) if (k === "fill" || k === "stroke") n.style.setProperty(k, v); else n.setAttribute(k, v); return n; }, make = (tag, o) => set_(document.createElementNS(NS, tag), o);
  set_(e, { viewBox: `${-w / 2 / k_} ${-t / 2 / k_} ${w / k_} ${t / k_}`, width: (w * size) / 100, height: (t * size) / 100, "aria-hidden": "true", class: "sym" + (cls && " " + cls), "data-name": name });
  const draw = (kind, d, k = 1, color = "currentColor") => make("path", kind.endsWith("fill") ? { d, fill: color, stroke: "none", ...(kind === "softfill" ? { "fill-opacity": .25 } : {}) }
    : { d, "stroke-width": thick * k * (kind === "dots" ? 1.25 : 1), fill: "none", stroke: color, ...(kind === "flat" ? { "stroke-linecap": "butt" } : {}), ...(kind === "dots" ? { "stroke-dasharray": "0 27.200", transform: "rotate(-90)" } : {}) });
  let g = make("g", {});
  parts.forEach(([kind, d, k], i) => {
    if (!kind.startsWith("cut")) return g.append(draw(kind, d, k));
    // What is drawn so far, with this line taken out of it.
    const mask = make("mask", { id: id + i, maskUnits: "userSpaceOnUse", x: -w, y: -t, width: 2 * w, height: 2 * t });
    mask.append(make("rect", { x: -w, y: -t, width: 2 * w, height: 2 * t, fill: "#fff", stroke: "none" }), draw(kind, d, k, "#000"));
    const inner = g;
    inner.setAttribute("mask", `url(#${id + i})`);
    g = make("g", {});
    g.append(mask, inner);
  });
  e.append(g);
  return e;
}
