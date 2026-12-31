/* 戒烟星球：首页「戒烟」卡片里的星球、愿望火箭、烟头陨石挑战和图鉴。
 *
 * 在页面主脚本之前加载，只往外露一个 HubPlanet；页面那边一律写 globalThis.HubPlanet?.xxx()，这个文件没取到时
 * 打卡和热力图照常能用，只是没有星球。反过来，这里用到的 $ / STATE / deckApi / toast 等都是主脚本里的，调用时才去取。
 *
 * 星球没有自己的存档：长什么样全由 deck.json 的 smoke 现算（规则见 hub_smoke.py，文案见 smoke-catalog.js），
 * 所以补打卡、撤回、换设备都对得上。画面是一张静态 SVG，只有打卡那一下、拆盒子和 3 分钟挑战会动，而且只动 transform / opacity
 * ——折叠屏和手机上不能有一直重绘的动画。计时、等级、成就、盒子和装扮在 smoke-game.js（HubGame），没取到就少那几块。
 * 安全：愿望的名字是自己填的字，进 HTML 前一律 escapeHtml。
 */
globalThis.HubPlanet = (() => {
  'use strict';
  const CAT = Object.assign({ stages: [], stops: [], items: [], stars: [], eggs: [], puff: { name: '', lines: [] } }, globalThis.SMOKE_CATALOG);
  const G = globalThis.HubGame;
  const el = (id) => document.getElementById(id);
  const e = (text) => escapeHtml(text);
  const R = 78, CRAVING_MS = 180000;

  // ===== 画 =====
  // 站在星球边缘的东西：脚底在 (0,0)，头朝上。
  const RIM_ART = {
    sprout: '<path d="M0 0V-9" stroke="#4f9d5b" stroke-width="1.8" stroke-linecap="round"/><path d="M0-8C-1-13-6-14-9-13-8-9-4-7 0-8Z" fill="#7fce7a"/><path d="M0-9C1-15 6-16 9-15 8-10 4-8 0-9Z" fill="#5fb866"/>',
    sapling: '<path d="M-1.3 0L-.8-9H.8L1.3 0Z" fill="#7a5a43"/><circle cx="-4" cy="-11" r="4.6" fill="#5fb866"/><circle cx="4" cy="-11.400" r="4.800" fill="#4f9d5b"/><circle cy="-16" r="5.600" fill="#7fce7a"/>',
    flag: '<path d="M0 0V-21" stroke="#c3cad6" stroke-width="1.6"/><path d="M.6-21C5-23 8-18.6 13-20.6V-12.6C8-10.6 5-15 .6-13Z" fill="#4cc38a"/>',
    grass: '<path d="M-6 0Q-7-6-10-8M-2 0Q-2-8-3-11M2 0Q3-7 6-10M6 0Q8-4 11-6" stroke="#69b86a" stroke-width="1.8" fill="none" stroke-linecap="round"/>',
    flower: '<path d="M0 0V-11" stroke="#4f9d5b" stroke-width="1.5"/><path d="M0-4Q-5-4-6-8Q-1-8 0-4Z" fill="#5fb866"/><g transform="translate(0 -14)"><circle cy="-3.4" r="2.8" fill="#f28a7c"/><circle cx="3.3" cy="-1" r="2.8" fill="#f28a7c"/><circle cx="2" cy="2.8" r="2.8" fill="#ec7466"/><circle cx="-2" cy="2.8" r="2.8" fill="#ec7466"/><circle cx="-3.3" cy="-1" r="2.8" fill="#f28a7c"/><circle r="2.2" fill="#ffd977"/></g>',
    mushroom: '<path d="M-2.4 0L-1.6-6H1.6L2.4 0Z" fill="#f2e6d3"/><path d="M-8-5.4C-8-12-4-14 0-14S8-12 8-5.4Z" fill="#e2604f"/><circle cx="-3.4" cy="-9" r="1.5" fill="#fff"/><circle cx="2.6" cy="-11" r="1.3" fill="#fff"/><circle cx="4.6" cy="-7.4" r="1" fill="#fff"/>',
    pine: '<rect x="-1.4" y="-5" width="2.8" height="5" fill="#7a5a43"/><path d="M0-27L6.5-17H-6.5Z" fill="#4c9a6b"/><path d="M0-21L8-11H-8Z" fill="#3f8a5e"/><path d="M0-15L9.5-4H-9.5Z" fill="#347a52"/>',
    bush: '<circle cx="-5" cy="-4" r="4.4" fill="#3f8b52"/><circle cx="4.6" cy="-4" r="4.6" fill="#4a9a5c"/><circle cy="-6.6" r="5" fill="#63b56d"/><circle cx="-3" cy="-6" r="1.2" fill="#f28a7c"/><circle cx="4" cy="-6" r="1.2" fill="#f28a7c"/><circle cx="1" cy="-9" r="1.2" fill="#f28a7c"/>',
    lighthouse: '<path d="M-5 0L-3.2-24H3.2L5 0Z" fill="#f6f1e7"/><path d="M-4.6-5L-4.2-10.5H4.2L4.6-5ZM-3.8-16L-3.4-21H3.4L3.8-16Z" fill="#d9574a"/><rect x="-3.6" y="-28.6" width="7.2" height="4.8" fill="#ffe08a"/><path d="M-4.8-28.4L0-33L4.8-28.4Z" fill="#3b4a5e"/><path d="M4-26.4L30-33V-19Z" fill="url(#beam)"/>',
    sheep: '<path d="M-4 0V-4M4 0V-4" stroke="#4a4240" stroke-width="1.8"/><circle cx="-5" cy="-7" r="4" fill="#fdf9f0"/><circle cx="5" cy="-7" r="4" fill="#f3ecdf"/><circle cy="-9.4" r="5.2" fill="#fdf9f0"/><circle cy="-5.4" r="4.4" fill="#f3ecdf"/><ellipse cx="-9" cy="-9" rx="3" ry="3.8" fill="#4a4240"/><circle cx="-10" cy="-9.8" r=".7" fill="#fff"/>',
    oak: '<path d="M-1.6 0L-1-11H1L1.6 0Z" fill="#7a5a43"/><circle cx="-5" cy="-13" r="6" fill="#4a9a5c"/><circle cx="5" cy="-13" r="6" fill="#3f8b52"/><circle cy="-19" r="7.4" fill="#63b56d"/><circle cx="-2.5" cy="-21" r="2.6" fill="#84cd86"/>',
    rabbit: '<ellipse cx="1" cy="-4.6" rx="5.4" ry="4.6" fill="#ece6de"/><circle cx="6.4" cy="-4" r="1.8" fill="#fff"/><path d="M-6-12C-9-20-6-22-4.4-20-3-17.600-3.400-14-4-12ZM-2-12C-2.600-20 1-21.600 2-19.200 2.400-16.600 1-13.600 0-12Z" fill="#ece6de"/><path d="M-5.600-13.600C-6.600-17.600-5.600-19-5-18.400-4.400-17-4.600-15-5-13.600Z" fill="#f0b3ae"/><circle cx="-3" cy="-10" r="4" fill="#f6f1ea"/><circle cx="-4.600" cy="-10.600" r=".8" fill="#2f2520"/><circle cx="-6.600" cy="-9" r=".7" fill="#e28a84"/>',
    fox: '<path d="M4-1C12 0 14-7 10-11 11-6 7-5 4-4Z" fill="#e08244"/><path d="M12-8.6C12-10 11-11 10-11 10.6-9.4 10.4-8.4 9.8-7.4Z" fill="#fff"/><path d="M-4 0C-5-8-2-11 1-11S6-7 5 0Z" fill="#ee9150"/><path d="M-2 0C-2.4-5-1-7 0-7S2.4-5 2 0Z" fill="#fff3e4"/><path d="M-6-13L-5.6-19.6L-1.6-16.4H2.2L6-19.6L6-13C5-9.6 2.4-8.4 0-8.4S-5-9.6-6-13Z" fill="#ee9150"/><path d="M-5.6-12.4C-3-12-1.4-11 0-8.6 1.4-11 3-12 5.8-12.4 4.6-9.6 2.4-8.4 0-8.4S-4.6-9.6-5.6-12.4Z" fill="#fff3e4"/><circle cx="-2.5" cy="-13.2" r=".9" fill="#2f2520"/><circle cx="2.7" cy="-13.2" r=".9" fill="#2f2520"/><circle cy="-9.2" r=".9" fill="#2f2520"/>',
    sakura: '<path d="M-1.6 0L-1-10H1L1.6 0Z" fill="#6d4c45"/><circle cx="-6" cy="-13" r="6" fill="#f0a6b4"/><circle cx="6" cy="-13" r="6" fill="#e593a4"/><circle cy="-19" r="7.8" fill="#f8c1ca"/><circle cx="-9" cy="-3" r="1" fill="#f8c1ca"/><circle cx="8" cy="-4" r="1" fill="#f8c1ca"/>',
    bench: '<path d="M-7 0V-4M7 0V-4" stroke="#4c5a70" stroke-width="1.700"/><rect x="-9.500" y="-5.600" width="19" height="2.200" rx="1" fill="#c98f5f"/><rect x="-9.500" y="-9" width="19" height="1.900" rx=".9" fill="#b27c4f"/><rect x="-9.500" y="-12" width="19" height="1.900" rx=".9" fill="#c98f5f"/><path d="M-7-5V-12M7-5V-12" stroke="#4c5a70" stroke-width="1.400"/>',
    windmill: '<path d="M-5.4 0L-3.4-19H3.4L5.4 0Z" fill="#efe4d0"/><path d="M-4.2-18.6L0-23L4.2-18.6Z" fill="#a05a45"/><rect x="-1.8" y="-6" width="3.6" height="6" fill="#7a5a43"/><g transform="translate(0 -17.6) rotate(22)" fill="#fff" stroke="#b9a98d" stroke-width=".6"><path d="M-1.4-1L-1.4-14H2.4L1-1Z"/><path d="M1-1.4L14-1.4V2.4L1 1Z"/><path d="M1.4 1L1.4 14H-2.4L-1 1Z"/><path d="M-1 1.4L-14 1.4V-2.4L-1-1Z"/></g><circle cy="-17.6" r="1.7" fill="#8a6a4f"/>',
    well: '<rect x="-6.500" y="-6.600" width="13" height="6.600" rx="1" fill="#9aa3b0"/><path d="M-6.500-3.300H6.500M-2-6.600V-3.300M3-3.300V0" stroke="#7d8694" stroke-width=".9"/><path d="M-5.400-6.600V-15M5.400-6.600V-15" stroke="#7a5a43" stroke-width="1.500"/><path d="M-9-14L0-20.500L9-14Z" fill="#a05a45"/><path d="M0-15V-10" stroke="#d8c7a4" stroke-width=".8"/><rect x="-1.900" y="-10.600" width="3.800" height="3.400" fill="#6da7c9"/>',
    cabin: '<rect x="-9" y="-11" width="18" height="11" fill="#c98f5f"/><path d="M-9-7.5H9M-9-4H9" stroke="#b27c4f" stroke-width=".8"/><path d="M-12-10.5L0-20L12-10.5Z" fill="#8c4a3c"/><rect x="4.6" y="-20" width="3" height="6" fill="#7a4337"/><rect x="-6" y="-8" width="4.6" height="4.6" fill="#ffe08a"/><rect x="1.6" y="-7.6" width="4.6" height="7.6" fill="#6b4632"/>',
    cat: '<path d="M4-1C10-1 10.500-8 7.500-11" stroke="#5b616e" stroke-width="2" fill="none" stroke-linecap="round"/><path d="M-4.600 0C-5.400-7-2-10 .6-10S5.600-7 5 0Z" fill="#6b7280"/><path d="M-2 0C-2.200-4-1-5.600.2-5.600S2.400-4 2.200 0Z" fill="#e8e4dc"/><path d="M-5.400-12L-5-18L-1.800-15.400H2L5.200-18L5.400-12C4.600-9 2.400-8 0-8S-4.600-9-5.400-12Z" fill="#6b7280"/><path d="M-3.400-12.400h2.200M1.200-12.400h2.200" stroke="#ffe08a" stroke-width="1.500" stroke-linecap="round"/><circle cy="-10.200" r=".7" fill="#f0b3ae"/>',
    lamp: '<path d="M0 0V-19" stroke="#8b97ab" stroke-width="1.7"/><path d="M-3 0H3" stroke="#8b97ab" stroke-width="2" stroke-linecap="round"/><circle cy="-21" r="9" fill="url(#glow)"/><path d="M-3-24H3L2-18.6H-2Z" fill="#ffe08a"/><path d="M-4-24L0-27L4-24Z" fill="#8b97ab"/>',
    sunflower: '<path d="M0 0V-15" stroke="#4f9d5b" stroke-width="1.800"/><path d="M0-6Q-6-6-7-11Q-1-11 0-6ZM0-4Q6-4 7-9Q1-9 0-4Z" fill="#5fb866"/><g transform="translate(0 -19)" fill="#ffc93c"><ellipse rx="2" ry="7"/><ellipse rx="7" ry="2"/><ellipse rx="2" ry="7" transform="rotate(45)"/><ellipse rx="2" ry="7" transform="rotate(-45)"/><circle r="3.400" fill="#7a4a28"/></g>',
    mailbox: '<path d="M0 0V-8" stroke="#8a6a4f" stroke-width="2.200"/><path d="M-6.500-8V-13.500A3.600 3.600 0 0 1-3-17H3A3.600 3.600 0 0 1 6.500-13.500V-8Z" fill="#d9574a"/><path d="M-6.500-8V-13.500A3.500 3.500 0 0 1 .5-13.500V-8Z" fill="#c04538"/><rect x="-5" y="-13" width="4" height="1.300" rx=".6" fill="#ffe2d8"/><path d="M4.600-12V-19H8.500V-16H4.600" fill="#ffd977"/>',
    house: '<rect x="-7" y="-17" width="14" height="17" fill="#e8dcc6"/><path d="M-9-16.5L0-24L9-16.5Z" fill="#4c7a9c"/><rect x="-4.6" y="-13.6" width="3.6" height="3.8" fill="#ffd977"/><rect x="1.2" y="-13.6" width="3.6" height="3.8" fill="#ffd977"/><rect x="-4.6" y="-7.4" width="3.6" height="3.8" fill="#ffd977"/><rect x="1" y="-7" width="4" height="7" fill="#7a5a43"/>',
    scope: '<path d="M0-8L-5 0M0-8L5 0M0-8V0" stroke="#5b6b82" stroke-width="1.5"/><g transform="translate(0 -10) rotate(-34)"><rect x="-8" y="-2.4" width="15" height="4.8" rx="1" fill="#cfd8e4"/><rect x="6" y="-3.2" width="4.4" height="6.4" rx="1" fill="#7f93ad"/></g>',
    penguin: '<path d="M-3.500 0H-.5M.5 0H3.500" stroke="#f0a03c" stroke-width="1.800" stroke-linecap="round"/><path d="M-5.500-6C-5.500-14-3-17.500 0-17.500S5.500-14 5.500-6C5.500-2 3-.6 0-.6S-5.500-2-5.500-6Z" fill="#35425a"/><path d="M-3.400-6C-3.400-11-1.800-12.500 0-12.500S3.400-11 3.400-6C3.400-3 2-1.600 0-1.600S-3.400-3-3.400-6Z" fill="#fdf9f0"/><path d="M-5.300-10L-8.200-5M5.300-10L8.200-5" stroke="#35425a" stroke-width="2.200" stroke-linecap="round"/><circle cx="-1.800" cy="-14.400" r=".9" fill="#fff"/><circle cx="1.800" cy="-14.400" r=".9" fill="#fff"/><path d="M-1.300-13L0-11.400L1.300-13Z" fill="#f0a03c"/>',
    swing: '<path d="M-10 0L-7-18H7L10 0" stroke="#a06b45" stroke-width="1.900" fill="none" stroke-linejoin="round"/><path d="M-2.600-18L-6.400-5M3.400-18L-.4-5" stroke="#d8c7a4" stroke-width=".9"/><path d="M-7.600-5.600L.8-4.200" stroke="#d9574a" stroke-width="2" stroke-linecap="round"/>',
    snowman: '<circle cy="-5" r="5.400" fill="#eef3f8"/><circle cy="-13" r="4" fill="#fafcff"/><path d="M-3.800-10.600H3.800L5-7.600H2" stroke="#d9574a" stroke-width="1.800" fill="none" stroke-linejoin="round"/><rect x="-3" y="-20.600" width="6" height="4.600" fill="#3b4a5e"/><path d="M-4.800-16.200H4.800" stroke="#3b4a5e" stroke-width="1.500"/><circle cx="-1.400" cy="-13.800" r=".7" fill="#2f2520"/><circle cx="1.500" cy="-13.800" r=".7" fill="#2f2520"/><path d="M0-13L4-12.200L0-11.800Z" fill="#f0a03c"/><circle cy="-5.800" r=".7" fill="#3b4a5e"/><circle cy="-3.200" r=".7" fill="#3b4a5e"/>',
    cactus: '<path d="M0 0V-17" stroke="#4a9a5c" stroke-width="5.400" stroke-linecap="round"/><path d="M-1-6H-6.600V-11M1-8.500H6.600V-14" stroke="#4a9a5c" stroke-width="3.300" fill="none" stroke-linecap="round" stroke-linejoin="round"/><path d="M-.8-2V-16M1.200-3V-15" stroke="#7fce7a" stroke-width=".7"/><circle cy="-20.200" r="2" fill="#f28a7c"/>',
    train: '<path d="M-14-.4H14" stroke="#7d8694" stroke-width="1"/><rect x="-13" y="-8" width="10" height="6" rx="1" fill="#4a79b5"/><rect x="-11.500" y="-6.800" width="2.800" height="2.400" fill="#ffe08a"/><rect x="-7.500" y="-6.800" width="2.800" height="2.400" fill="#ffe08a"/><rect x="-1.500" y="-7" width="13" height="5" rx="1.400" fill="#d9574a"/><rect x="-1.500" y="-11.500" width="5.600" height="6" fill="#c04538"/><rect x="0" y="-10" width="2.800" height="2.500" fill="#ffe08a"/><rect x="7.500" y="-10.500" width="2" height="4" fill="#3b4a5e"/><path d="M-3-3.500H-1.500" stroke="#3b4a5e" stroke-width="1"/><g fill="#3b4a5e"><circle cx="-10.500" cy="-1.600" r="1.500"/><circle cx="-5.500" cy="-1.600" r="1.500"/><circle cx="1" cy="-1.600" r="1.500"/><circle cx="5" cy="-1.600" r="1.500"/><circle cx="9" cy="-1.600" r="1.500"/></g>',
    dandelion: '<path d="M0 0Q-1-8 0-15" stroke="#4f9d5b" stroke-width="1.400" fill="none"/><path d="M0-1Q-5-2-7-5Q-2-5 0-1Z" fill="#5fb866"/><circle cy="-18" r="5.400" fill="#e9eef5" opacity=".55"/><path d="M0-18L0-24M0-18L4.200-22.200M0-18L6-18M0-18L4.200-13.800M0-18L-4.200-22.200M0-18L-6-18M0-18L-4.200-13.800" stroke="#fdfdfd" stroke-width=".8"/><circle cy="-18" r="1.300" fill="#c9a86a"/><g stroke="#fdfdfd" stroke-width=".7"><path d="M9-23l2 2M12-24l-1 3M13-17l2 1M15.500-19l-.5 3"/></g>',
    piano: '<path d="M-10-9.500C-10-15-2-17 2-14.500S10-13 10-9.500V-5H-10Z" fill="#35425a"/><path d="M-9-14L8-22L9.500-12.500Z" fill="#2a3447"/><rect x="-10" y="-7" width="20" height="2.300" fill="#fdf9f0"/><path d="M-7-7V-5.600M-4-7V-5.600M-1-7V-5.600M2-7V-5.600M5-7V-5.600M8-7V-5.600" stroke="#2a3447" stroke-width="1.100"/><path d="M-8-4.600V0M8-4.600V0" stroke="#35425a" stroke-width="1.900"/>',
    owl: '<path d="M-10-1.400H10" stroke="#7a5a43" stroke-width="2.600" stroke-linecap="round"/><path d="M-6-9C-6-16-3.500-18.500 0-18.500S6-16 6-9C6-4.500 3.500-2.400 0-2.400S-6-4.500-6-9Z" fill="#9a7452"/><path d="M-5.500-15L-6.500-20L-2-17.500ZM5.500-15L6.500-20L2-17.500Z" fill="#9a7452"/><path d="M-3.400-6.500Q0-9.500 3.400-6.500Q2.500-3 0-3T-3.400-6.500Z" fill="#d9bd95"/><circle cx="-2.500" cy="-13" r="2.500" fill="#fff6dc"/><circle cx="2.500" cy="-13" r="2.500" fill="#fff6dc"/><circle cx="-2.200" cy="-13" r="1.200" fill="#2f2520"/><circle cx="2.200" cy="-13" r="1.200" fill="#2f2520"/><path d="M-1-11L0-9.400L1-11Z" fill="#f0a03c"/>',
    camp: '<path d="M-11 0L0-15L11 0Z" fill="#e2a43f"/><path d="M0-15L11 0H4Z" fill="#c4872c"/><path d="M-3.4 0L0-9L3.4 0Z" fill="#5a3f28"/><g transform="translate(16 0)"><path d="M-4-1L4 0M4-1L-4 0" stroke="#6d4c35" stroke-width="1.6"/><circle cy="-4" r="8" fill="url(#glow)"/><path d="M0-10C4-6 3.4-1.4 0-1.2S-4-5 0-10Z" fill="#ff9d4a"/><path d="M0-6.4C2-4 1.6-1.6 0-1.4S-2-4 0-6.4Z" fill="#ffe08a"/></g>',
    shield: '<path d="M-8 0L-6.500-17L0-24L6.500-17L8 0Z" fill="#8f99a8"/><path d="M0-24L6.500-17L8 0H2Z" fill="#76808f"/><path d="M0-17C2.500-15.500 4-15.500 4.600-15.500 4.600-10.500 3-7.500 0-6-3-7.500-4.600-10.500-4.600-15.500-4-15.500-2.500-15.500 0-17Z" fill="#8fd8ff"/><circle cx="-4" cy="-3.400" r="1.200" fill="#5f6876"/><circle cx="4" cy="-2.600" r="1.600" fill="#5f6876"/>',
    piggy: '<ellipse cy="-7" rx="8.4" ry="6.4" fill="#f3b04c"/><path d="M-4 0V-3M4 0V-3" stroke="#d8923a" stroke-width="2.6"/><circle cx="-8.6" cy="-7" r="2.2" fill="#ffd08a"/><circle cx="-4.6" cy="-9" r=".9" fill="#5a3f28"/><path d="M-1-13.6H3" stroke="#a96a22" stroke-width="1.4"/><circle cx="1" cy="-17.4" r="2.9" fill="#ffe08a" stroke="#d8a63a" stroke-width=".8"/>',
    stump: '<path d="M-8 0C-6.500-3-6.500-6-6.500-9H6.500C6.500-6 6.500-3 8 0Z" fill="#8a6a4f"/><ellipse cy="-9" rx="6.500" ry="2.500" fill="#d9bd95"/><ellipse cy="-9" rx="3.400" ry="1.200" fill="none" stroke="#a98660" stroke-width=".8"/><path d="M1-9V-17" stroke="#4f9d5b" stroke-width="1.600"/><path d="M1-15C0-20-5-21-7.500-20-6.500-16-3-14 1-15Z" fill="#7fce7a"/><path d="M1-17C2-22 6-23 8.500-22 7.500-18 5-16 1-17Z" fill="#5fb866"/>',
    stele: '<rect x="-8" y="-3" width="16" height="3" rx=".6" fill="#6d7788"/><rect x="-5.500" y="-24" width="11" height="21" rx="1.400" fill="#a5afbf"/><path d="M1.500-24H4A1.500 1.500 0 0 1 5.500-22.500V-3H1.500Z" fill="#8d97a8"/><path d="M-3.400-20.500V-7M-1.200-20.500V-7M1-20.500V-7M3.200-20.500V-7M-4.200-9.500L4-18" stroke="#5a6475" stroke-width="1"/>',
    gift: '<rect x="-7" y="-9" width="14" height="9" rx="1.400" fill="#e2604f"/><rect x="-8.300" y="-12" width="16.600" height="4.200" rx="1.200" fill="#f0796a"/><rect x="-1.400" y="-12" width="2.800" height="12" fill="#ffe2a0"/><path d="M0-12C-6-18-8-12 0-12ZM0-12C6-18 8-12 0-12Z" fill="none" stroke="#ffe2a0" stroke-width="1.600"/>',
  };
  // 海里、陆地上的（跟着星球转）和天上的（不转）：中心在 (0,0)。
  const FREE_ART = {
    whale: '<path d="M-13 1C-12-8 4-10 11-2 13-1 15-4 17-6 18-2 17 2 13 4 8 8-10 9-13 1Z" fill="#35506e"/><path d="M-12 3C-6 6 4 6 10 3 6 8-9 8-12 3Z" fill="#dfe9f2"/><circle cx="-8" cy="-.6" r="1" fill="#fff"/><path d="M-5-7Q-6-12-9-12M-5-7Q-4-12-1-12" stroke="#cdeefb" stroke-width="1.600" fill="none" stroke-linecap="round"/>',
    boat: '<path d="M-9 4H9L6 9H-6Z" fill="#a05a45"/><path d="M0 4V-11" stroke="#7a5a43" stroke-width="1.200"/><path d="M1-11L9 2H1Z" fill="#fdf9f0"/><path d="M-1-8L-7 2H-1Z" fill="#f3b04c"/>',
    island: '<ellipse cy="6" rx="12" ry="4.500" fill="#e6d3a0"/><ellipse cy="5" rx="8" ry="2.800" fill="#79c07a"/><path d="M0 5Q1-2 3-6" stroke="#8a6a4f" stroke-width="1.700" fill="none"/><path d="M3-6Q-3-10-7-6M3-6Q3-13-2-13M3-6Q9-11 12-7M3-6Q8-4 9 0" stroke="#4a9a5c" stroke-width="2" fill="none" stroke-linecap="round"/>',
    iceberg: '<path d="M-10 4L-6-5L-2-2L2-10L9 4Z" fill="#eaf6fd"/><path d="M2-10L9 4H3Z" fill="#c4e2f2"/><path d="M-12 4H12L6 8H-7Z" fill="#8fc6e2" opacity=".8"/>',
    dolphin: '<path d="M-12 5C-9-5 3-9 12 1 9 0 7 1 5 2 6 4 5 6 4 7 2 5 1 4 0 3-4 3-8 4-12 5Z" fill="#7fb2d6"/><path d="M-2-4C0-8 3-9 5-9 4-7 3.500-5 3.500-3.500Z" fill="#6a9cc2"/><path d="M-12 5C-14 4-15 6-16 8-13 8-12 8-11 6Z" fill="#6a9cc2"/><circle cx="8" cy="-.8" r=".8" fill="#22344a"/><path d="M-6 9Q0 6 8 9" stroke="#cdeefb" stroke-width="1.300" fill="none" stroke-linecap="round"/>',
    field: '<path d="M-11 6L-8-6H9L12 6Z" fill="#e6c260"/><path d="M-7 6L-5-6M-2 6L-1-6M3 6V-6M8 6L5-6" stroke="#c49b3c" stroke-width="1.400"/>',
    volcano: '<path d="M-13 8L-4-5H4L13 8Z" fill="#8c6a5a"/><path d="M-4-5H4L6-2 3 0 0-2-3 1-6-2Z" fill="#e2604f"/><g fill="#eef3f8" opacity=".9"><circle cx="-1" cy="-9" r="2.600"/><circle cx="3" cy="-12" r="3.200"/></g>',
    spring: '<ellipse cy="3" rx="11" ry="5" fill="#d8cdb8"/><ellipse cy="3" rx="8.600" ry="3.500" fill="#7fd0e2"/><path d="M-4-1Q-6-4-4-6T-4-11M1-1Q-1-4 1-6T1-11M6-1Q4-4 6-6T6-11" stroke="#fff" stroke-width="1.300" fill="none" stroke-linecap="round" opacity=".9"/>',
    cloud: '<g fill="var(--pl-white)"><circle cx="-8" cy="2" r="5.600"/><circle cy="-2" r="7.400"/><circle cx="9" cy="2" r="5.800"/><rect x="-13" y="1.600" width="27" height="6" rx="3"/></g><path d="M-9 5H9" stroke="#d4deea" stroke-width="1.400" stroke-linecap="round"/>',
    birds: '<path d="M-12 2Q-9-3-6 1Q-3-3 0 2M-1-5Q2-10 5-6Q8-10 11-5M3 8Q5.500 4 8 7Q10.500 4 13 8" stroke="var(--pl-ink)" stroke-width="1.600" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
    balloon: '<path d="M-9-4C-9-11-5-14.500 0-14.500S9-11 9-4C9 0 5 4 2.500 6.500H-2.500C-5 4-9 0-9-4Z" fill="#e2604f"/><path d="M-4-4C-4-11-2-14.500 0-14.500S4-11 4-4C4 0 2 4 1 6.500H-1C-2 4-4 0-4-4Z" fill="#ffd977"/><path d="M-2.500 6.500L-2 10.500M2.500 6.500L2 10.500" stroke="#a98660" stroke-width=".8"/><rect x="-2.800" y="10.500" width="5.600" height="4" rx=".8" fill="#a06b45"/>',
    kite: '<path d="M0-12L8-2L0 8L-8-2Z" fill="#8fd8ff"/><path d="M0-12L8-2H0ZM-8-2H0V8Z" fill="#f28a7c"/><path d="M0 8Q-4 12 0 14T1 16" stroke="var(--pl-ink)" stroke-width="1" fill="none"/><path d="M-3 11l3 1.500 2-2M-1.500 15l2-1.500 2.500 1.500" stroke="#ffd977" stroke-width="1.300" fill="none"/>',
    rainbow: '<g fill="none" stroke-width="2.200"><path d="M-14 8A14 14 0 0 1 14 8" stroke="#f28a7c"/><path d="M-11.800 8A11.800 11.800 0 0 1 11.800 8" stroke="#ffd977"/><path d="M-9.600 8A9.600 9.600 0 0 1 9.600 8" stroke="#7fce7a"/><path d="M-7.400 8A7.400 7.400 0 0 1 7.400 8" stroke="#7cc8f5"/></g>',
    plane: '<path d="M-13 3L13-8L2 9L-2 3Z" fill="var(--pl-white)"/><path d="M13-8L-2 3L-1 10L2.500 5Z" fill="#c6d2e0"/><path d="M-15 9Q-19 9-21 12" stroke="var(--pl-ink)" stroke-width="1" stroke-dasharray="2 2" fill="none"/>',
    lantern: '<circle r="15" fill="url(#glow)"/><path d="M-6.500 7L-8-5C-8-9.500-4-11 0-11S8-9.500 8-5L6.500 7Z" fill="#ff9d4a"/><path d="M-3 7L-3.600-5C-3.600-9-2-11 0-11S3.600-9 3.600-5L3 7Z" fill="#ffc36b"/><rect x="-6.500" y="7" width="13" height="2" rx="1" fill="#a05a45"/>',
    comet: '<path d="M-3 2L15-13L1 7Z" fill="url(#beam)"/><path d="M-6 1L16-9L-2 8Z" fill="#8fd8ff" opacity=".4"/><circle cx="-5" cy="5" r="5" fill="#dff4ff"/><circle cx="-6" cy="4" r="2.200" fill="#fff"/>',
    ufo: '<path d="M-6 3L-11 15H11L6 3Z" fill="url(#beam)" opacity=".8"/><path d="M-6-2C-6-8-3-10 0-10S6-8 6-2Z" fill="#bfe9f7"/><circle cx="0" cy="-5" r="2.400" fill="#7fce7a"/><ellipse cy="0" rx="13.500" ry="4.200" fill="#9aa7bd"/><ellipse cy="-1" rx="13.500" ry="3.200" fill="#c6d0df"/><circle cx="-8" cy=".4" r="1.100" fill="#ffd977"/><circle cy="1.200" r="1.100" fill="#f28a7c"/><circle cx="8" cy=".4" r="1.100" fill="#ffd977"/>',
    sunrise: '<circle r="15" fill="url(#glow)"/><circle r="8" fill="#ffc93c"/><g stroke="#ffc93c" stroke-width="1.700" stroke-linecap="round"><path d="M0-11V-14M0 11V14M-11 0H-14M11 0H14M-7.800-7.800L-10-10M7.800-7.800L10-10M-7.800 7.800L-10 10M7.800 7.800L10 10"/></g><path d="M-4-1Q-2.800.6-1.600-1M1.600-1Q2.800.6 4-1" stroke="#7a4a28" stroke-width="1" fill="none" stroke-linecap="round"/><circle cy="3.200" r="1.300" fill="#7a4a28"/>',
    firework: '<g stroke-width="1.700" stroke-linecap="round"><path d="M0-5V-13M0 5V13M-5 0H-13M5 0H13" stroke="#ffd977"/><path d="M-3.500-3.500L-9-9M3.500-3.500L9-9M-3.500 3.500L-9 9M3.500 3.500L9 9" stroke="#f28a7c"/></g><g fill="#8fd8ff"><circle cx="-5" cy="-12" r="1.100"/><circle cx="5" cy="-12" r="1.100"/><circle cx="12" cy="-5" r="1.100"/><circle cx="12" cy="5" r="1.100"/><circle cx="5" cy="12" r="1.100"/><circle cx="-5" cy="12" r="1.100"/><circle cx="-12" cy="5" r="1.100"/><circle cx="-12" cy="-5" r="1.100"/></g><circle r="1.900" fill="#fff"/>',
  };
  // 各就各位：边缘上的按角度（0 = 正上方，顺时针），早来的都在看得见的上半圈。
  const RIM_AT = { sprout: 0, fox: -10, grass: 9, flag: -20, flower: 18, cabin: 28, windmill: -30, sakura: 39, mushroom: -40, bush: 49, pine: -49,
    lighthouse: 58, cat: -58, rabbit: 68, sheep: -68, camp: 77, oak: -78, house: 91, well: -88, lamp: 100, scope: -98, bench: 109, mailbox: -107,
    sunflower: 118, penguin: -116, piggy: 127, snowman: -125, swing: 137, cactus: -134, dandelion: 146, train: -146, piano: 156, shield: -158,
    owl: 166, stump: -168, stele: 175 };
  const LAND_AT = { whale: [-4, 25, 1], boat: [54, -25, .95], island: [-55, -10, .95], iceberg: [2, -13, .85], dolphin: [-40, 63, .85],
    field: [57, 27, .95], volcano: [-52, 33, .85], spring: [-34, -57, .85] };
  const SKY_AT = { cloud: [108, -26, 1], birds: [-66, -106, 1], balloon: [-126, -28, 1], kite: [58, -107, .95], plane: [122, 6, .95],
    lantern: [-137, 8, .9], comet: [22, -114, .9], ufo: [124, 40, 1], sunrise: [-122, 84, 1], firework: [130, 82, .95] };
  const PAL_AT = [88, 98, 1.2];
  const CRATER_AT = [[-10, -68], [34, -58], [60, 2], [-62, 14], [10, 74], [40, 46]];
  const GIFT_AT = [182, 191, -177];
  const ITEM_KEYS = CAT.items.map(i => i.key);

  // 每次画都要同一颗星球：位置用固定种子的伪随机数，不用 Math.random。
  function seeded(seed) { let s = seed; return () => (s = (s * 16807) % 2147483647) / 2147483647; }
  const f1 = (n) => n.toFixed(1);
  let serial = 0;

  function art(key, id) { return (RIM_ART[key] || FREE_ART[key] || '').replace(/url\(#(\w+)\)/g, (_, name) => `url(#${id}${name})`); }
  function sharedDefs(id) {
    return `<radialGradient id="${id}glow"><stop offset="0" stop-color="#ffd977" stop-opacity=".6"/><stop offset="1" stop-color="#ffd977" stop-opacity="0"/></radialGradient>
      <linearGradient id="${id}beam"><stop offset="0" stop-color="#ffe9a8" stop-opacity=".75"/><stop offset="1" stop-color="#ffe9a8" stop-opacity="0"/></linearGradient>`;
  }
  // 图鉴里的小图。
  function iconSvg(key, name) {
    const id = 'pi' + (++serial), box = key === 'camp' ? '-15 -30 42 40' : RIM_ART[key] ? '-15 -29 30 31' : '-17 -17 34 34';
    return `<svg viewBox="${box}" ${name ? `role="img" aria-label="${e(name)}"` : 'aria-hidden="true"'}><defs>${sharedDefs(id)}</defs>${art(key, id)}</svg>`;
  }

  // m：model() 的结果；opts.pop：刚长出来、要弹一下的那几样；opts.rot：转了多少度。
  function planetSvg(m, opts) {
    const o = opts || {}, id = 'pl' + (++serial), total = m.st.total, pop = o.pop || [], have = new Set(m.items.map(i => i.key).concat(m.eggs)), wear = m.wear || {};
    const stage = total >= 14 ? 4 : total >= 7 ? 3 : total >= 3 ? 2 : total >= 1 ? 1 : 0;
    const base = wear.sea ? wear.sea.v[0] : ['#6f7078', '#7d756e', '#97815f', '#3f8fb8', '#3a86b4'][stage], air = wear.air ? wear.air.v[0] : stage >= 3 ? '#7cc8f5' : stage ? '#c9c2ae' : '#9a9aa2';
    const [land, light] = wear.land ? wear.land.v : [['#5f6068', '#6b655f', '#79a85a', '#6cb56a', '#58a763'][stage], ['#7f8089', '#8d857c', '#8fbb67', '#8cc97d', '#74bd74'][stage]];
    const size = total <= 14 ? 1.12 : total <= 30 ? 1 : .92;
    const wrap = (key, inner) => `<g data-planet-item="${key}"${pop.includes(key) ? ' class="pl-pop"' : ''}>${inner}</g>`;
    let s = `<svg class="planet-svg" viewBox="-150 -122 300 240" role="img" aria-label="${e(ariaText(m))}"><defs>${sharedDefs(id)}
      <clipPath id="${id}c"><circle r="${R}"/></clipPath>
      <radialGradient id="${id}sh" cx=".34" cy=".26" r=".86"><stop offset="0" stop-color="#fff" stop-opacity=".34"/><stop offset=".36" stop-color="#fff" stop-opacity="0"/><stop offset=".68" stop-color="#0a1024" stop-opacity=".12"/><stop offset="1" stop-color="#0a1024" stop-opacity=".62"/></radialGradient>
      <radialGradient id="${id}at"><stop offset=".7" stop-color="${air}" stop-opacity="${wear.air ? .72 : .42}"/><stop offset="1" stop-color="${air}" stop-opacity="0"/></radialGradient>
      <radialGradient id="${id}nb"><stop offset="0" stop-color="#b98cff" stop-opacity=".5"/><stop offset=".55" stop-color="#5fa8ff" stop-opacity=".2"/><stop offset="1" stop-color="#5fa8ff" stop-opacity="0"/></radialGradient>
      <radialGradient id="${id}fg"><stop class="pl-fog-0" offset="0"/><stop class="pl-fog-1" offset=".55"/><stop class="pl-fog-2" offset="1"/></radialGradient>
      <linearGradient id="${id}au"><stop offset="0" stop-color="#4fe0b0" stop-opacity="0"/><stop offset=".4" stop-color="#4fe0b0" stop-opacity=".75"/><stop offset=".75" stop-color="#8fd8ff" stop-opacity=".6"/><stop offset="1" stop-color="#8fd8ff" stop-opacity="0"/></linearGradient></defs>`;
    // 夜空：底下一层是背景，图鉴长满以后每天点亮的那些更大更暖。
    const r = seeded(41);
    s += '<g class="pl-stars">';
    for (let i = 0; i < 34; i++) { const x = -150 + r() * 300, y = -122 + r() * 240, z = .4 + r() * .9, a = .25 + r() * .6; if (x * x + y * y > 12100) s += `<circle cx="${f1(x)}" cy="${f1(y)}" r="${f1(z)}" opacity="${a.toFixed(2)}"/>`; }
    s += '</g><g class="pl-lit">';
    const q = seeded(733);
    for (let i = 0, lit = Math.min(m.stars, 400); i < lit;) { const a = q() * 6.283, d = 104 + q() * 78, x = Math.cos(a) * d, y = Math.sin(a) * d; if (Math.abs(x) > 148 || y < -120 || y > 116) continue; i++; s += `<circle cx="${f1(x)}" cy="${f1(y)}" r="${f1((.9 + q() * .9) * (lit > 120 ? .72 : 1))}"/>`; }
    s += '</g>';
    if (wear.sky && G) s += `<g data-planet-sky="${wear.sky.key}">${G.skyArt(wear.sky.key, seeded(7))}</g>`;
    if (total >= 150) s += `<ellipse cx="70" cy="-52" rx="86" ry="44" transform="rotate(-24 70 -52)" fill="url(#${id}nb)"/><ellipse cx="-88" cy="62" rx="70" ry="34" transform="rotate(-24 -88 62)" fill="url(#${id}nb)"/>`;
    if (total >= 90 && G) s += G.streaks([[-92, -88, 24], [92, -76, 18], [-146, 58, 18]]);
    if (total >= 300 && G) s += G.whale('translate(-52 92) scale(1.050)');
    if (total >= 365) s += `<circle r="${f1(R * 1.3)}" fill="none" stroke="#ffd977" stroke-width="10" opacity=".22"/><circle r="${f1(R * 1.18)}" fill="none" stroke="#ffd977" stroke-width="9" opacity=".34"/>`;
    s += `<circle r="${f1(R * 1.36)}" fill="url(#${id}at)"/>`;
    if (total >= 50) s += `<g fill="none" stroke="url(#${id}au)" stroke-linecap="round"><path d="M-96-62Q-40-122 30-108T116-56" stroke-width="9" opacity=".45"/><path d="M-104-50Q-46-116 26-100T110-44" stroke-width="4" opacity=".8"/><path d="M-84-78Q-30-128 40-116" stroke-width="3" opacity=".5"/></g>`;
    if (have.has('rainbow')) s += wrap('rainbow', '<g fill="none" stroke-width="3" opacity=".9"><path d="M-109-14A110 110 0 0 1-38-103" stroke="#f28a7c"/><path d="M-106-14A107 107 0 0 1-37-100" stroke="#ffd977"/><path d="M-103-13A104 104 0 0 1-36-97" stroke="#7fce7a"/><path d="M-100-13A101 101 0 0 1-35-94" stroke="#7cc8f5"/></g>');
    s += ringSvg(m, false);
    if (total >= 180) s += `<g transform="translate(-118 -68) scale(.86)"><circle r="27" fill="#ffcf8a" opacity=".16"/>${total >= 240 ? '<path d="M-31 6A31 7 -14 0 1 31-6" stroke="#ebc79a" stroke-width="2.600" fill="none" opacity=".7"/>' : ''}<circle r="19" fill="#d9925f"/><path d="M-19-3Q0 4 19-4V2Q0 10-19 3Z" fill="#c07a49"/><path d="M-15-11Q0-6 15-12" stroke="#ebb386" stroke-width="3" fill="none"/><circle r="19" fill="url(#${id}sh)"/>${total >= 240 ? '<path d="M-31 6A31 7 -14 0 0 31-6" stroke="#ebc79a" stroke-width="2.600" fill="none"/>' : ''}<g transform="translate(0 -18) scale(.6)">${RIM_ART.sprout}</g></g>`;
    // 会跟着手指转的一整颗：边缘上的东西 + 星球本体
    s += `<g data-planet-body transform="rotate(${f1(o.rot || 0)})">`;
    const rim = Object.keys(RIM_AT).filter(k => have.has(k)).sort((a, b) => Math.abs(RIM_AT[b]) - Math.abs(RIM_AT[a]));
    for (const key of rim) {
      const grownUp = key === 'sprout' && total >= 14, big = key === 'sprout' && total < 3 ? 1.5 : size;
      s += `<g transform="rotate(${RIM_AT[key]}) translate(0 ${f1(-R + 1.6)}) scale(${big})">${wrap(key, art(grownUp ? 'sapling' : key, id))}</g>`;
    }
    m.got.slice(-GIFT_AT.length).forEach((g, i) => { s += `<g transform="rotate(${GIFT_AT[i]}) translate(0 ${f1(-R + 1.6)}) scale(.9)"><g data-planet-gift="${i}">${RIM_ART.gift}</g></g>`; });
    s += `<circle r="${R}" fill="${base}"/><g clip-path="url(#${id}c)">${groundSvg(m, stage, land, light, id, wrap, have)}</g></g>`;
    s += `<circle class="pl-shade" r="${R}" fill="url(#${id}sh)"/>`;
    if (total >= 30) s += '<g transform="translate(128 -64)"><circle class="pl-halo" r="17"/><circle r="11" fill="#e9e4d6"/><circle cx="-3" cy="-2" r="2.6" fill="#cfc8b6"/><circle cx="4" cy="4" r="1.8" fill="#cfc8b6"/><circle cx="3" cy="-5" r="1.2" fill="#cfc8b6"/></g>';
    if (total >= 75) s += '<g transform="translate(103 -72)"><circle class="pl-halo" r="10"/><circle r="6" fill="#b9cbe6"/><circle cx="-1.500" cy="-1" r="1.500" fill="#9db3d4"/><circle cx="2" cy="2" r="1" fill="#9db3d4"/></g>';
    if (total >= 60) s += '<g transform="translate(-130 44) rotate(18)"><rect x="-19" y="-5" width="13" height="10" rx="1" fill="#4a79b5"/><rect x="6" y="-5" width="13" height="10" rx="1" fill="#4a79b5"/><path d="M-12.5-5V5M12.5-5V5M-19 0H-6M6 0H19" stroke="#9cc4ee" stroke-width=".7"/><rect x="-5" y="-7" width="10" height="14" rx="3" fill="#e6ebf2"/><circle cy="-1" r="2.2" fill="#ffd977"/></g>';
    for (const key of Object.keys(SKY_AT)) if (have.has(key)) { const [x, y, k] = SKY_AT[key]; s += `<g transform="translate(${x} ${y}) scale(${k})">${wrap(key, art(key, id))}</g>`; }
    if (wear.pal && G) s += `<g transform="translate(${PAL_AT[0]} ${PAL_AT[1]}) scale(${PAL_AT[2]})">${wrap('pal', G.palArt[wear.pal.key])}</g>`;
    if (!total && m.reached >= 8) s += `<path d="M-150-100L-120-122L52 40Q30 76-14 66Z" fill="url(#${id}beam)" opacity=".55"/>`;
    s += ringSvg(m, true) + fogSvg(m, id);
    // 还没长出东西：烟里有个小家伙在等，每到一站就看清一点
    if (!total) s += `<g transform="translate(2 8)">${m.reached ? wrap('puff', puffSvg(m.reached, id)) : puffSvg(0, id)}</g>`;
    return s + '</svg>';
  }

  // 小团：n = 到了第几站。先是一双眼睛，然后竖起耳朵、看清轮廓、坐起来，满一天站到地上。
  function puffSvg(n, id) {
    const seen = n >= 9 ? 1 : n >= 7 ? .9 : n >= 6 ? .5 : 0, eye = seen >= .9 ? '#3d352d' : '#5a5046';
    let s = '';
    if (n && !seen) s += '<path d="M-19-9Q-21-25-9-19" fill="#f4e3c0" opacity=".55"/>';
    if (seen) s += `<g opacity="${seen}">${n >= 9 ? '<path d="M-9 20V29M9 20V29" stroke="#dcc597" stroke-width="7" stroke-linecap="round"/>' : ''}<path d="M-22-8Q-27-31-9-21ZM22-8Q27-31 9-21Z" fill="#f4e3c0" stroke="#d3bb8c" stroke-width="1.200"/><path d="M-18.500-12Q-20-23-11.500-18.500ZM18.500-12Q20-23 11.500-18.500Z" fill="#eeb3a0"/>
      <path d="M-26 3C-26-16-14-23 0-23S26-16 26 3 14 25 0 25-26 20-26 3Z" fill="#f4e3c0" stroke="#d3bb8c" stroke-width="1.200"/><ellipse cy="13" rx="15" ry="9.500" fill="#fdf5e2"/>${n >= 7 ? '<path d="M-24 8Q-30 12-26 17M24 8Q30 12 26 17" stroke="#dcc597" stroke-width="5.500" stroke-linecap="round" fill="none"/><ellipse cx="-17" cy="6" rx="4" ry="2.500" fill="#f2a48f" opacity=".8"/><ellipse cx="17" cy="6" rx="4" ry="2.500" fill="#f2a48f" opacity=".8"/><path d="M-3 6Q0 9 3 6" stroke="#6d5a48" stroke-width="1.600" stroke-linecap="round" fill="none"/>' : ''}</g>`;
    else s += `<circle cx="-11" r="13" fill="url(#${id}glow)" opacity=".5"/><circle cx="11" r="13" fill="url(#${id}glow)" opacity=".5"/>`;
    return s + (seen >= .9 ? `<g fill="${eye}"><circle cx="-10" cy="-1" r="3.400"/><circle cx="10" cy="-1" r="3.400"/></g><g fill="#fff"><circle cx="-8.900" cy="-2.200" r="1.200"/><circle cx="11.100" cy="-2.200" r="1.200"/></g>`
      : `<g fill="#ffe9a8"><ellipse cx="-11" rx="3.200" ry="4"/><ellipse cx="11" rx="3.200" ry="4"/></g><g fill="${eye}"><circle cx="-10.400" cy=".600" r="1.300"/><circle cx="11.600" cy=".600" r="1.300"/></g>`);
  }

  function groundSvg(m, stage, land, light, id, wrap, have) {
    const total = m.st.total;
    let s = '';
    if (stage <= 1) s += [[-30, -20, 13], [24, -36, 8], [34, 16, 16], [-14, 34, 10], [-52, 22, 7], [6, -2, 6], [8, 58, 9]].map(([x, y, r]) => `<circle cx="${x}" cy="${y}" r="${r}" fill="${land}"/><path d="M${x - r} ${y}A${r} ${r} 0 0 0 ${x + r} ${y}" fill="none" stroke="${light}" stroke-width="1.6" opacity=".7"/>`).join('');
    if (stage <= 1 && (m.reached >= 4 || stage)) s += '<ellipse cx="38" cy="42" rx="11" ry="5" fill="#6cc3e6"/><path d="M32 41h6" stroke="#d8f1fb" stroke-width="1.400" stroke-linecap="round"/>';
    if (stage === 1) s += '<path d="M4-80L-4-66L6-56L-2-42L7-33" stroke="#ffe2a0" stroke-width="2.200" fill="none" stroke-linejoin="round" opacity=".85"/>';
    if (stage === 1 && total >= 2) s += '<path d="M-34-84Q0-58 36-82L30-68Q0-48-30-68Z" fill="#7fae66" opacity=".9"/><circle cx="-30" cy="-22" r="6" fill="#7fae66"/><circle cx="32" cy="12" r="7" fill="#7fae66"/><circle cx="-10" cy="32" r="4" fill="#7fae66"/>';
    if (stage >= 2) {
      const shore = stage >= 3 ? '#e6d3a0' : '#86704f';
      s += ['M-90-60Q-50-96 0-88T74-66Q60-44 34-50T4-32Q-14-16-34-30T-66-34Q-84-34-90-60Z', 'M22 4Q44-14 66-2T92 34Q74 62 52 48T24 34Q8 22 22 4Z', 'M-74 16Q-52 2-34 14T-20 44Q-30 64-50 56T-78 40Q-86 28-74 16Z', 'M-14 66Q8 54 30 66T34 96H-24Q-26 76-14 66Z']
        .map(d => `<path d="${d}" fill="${land}" stroke="${shore}" stroke-width="3.4" stroke-linejoin="round"/>`).join('');
      s += `<path d="M-62-62Q-30-76 6-70M-40-46Q-20-52-2-48M44 12Q58 8 70 20M-58 26Q-46 22-38 32" stroke="${light}" stroke-width="5" stroke-linecap="round" fill="none" opacity=".75"/>`;
      if (stage === 2 && total >= 5) s += '<path d="M-26 0Q-14-12 4-8T28 0Q20 14 2 12T-26 0Z" fill="#5fb4dc" stroke="#e6d3a0" stroke-width="2.600"/><path d="M-10 0H2M-2 5H10" stroke="#d8f1fb" stroke-width="1.600" stroke-linecap="round"/>';
      if (stage >= 3) s += '<path d="M10-84Q2-66 14-58T8-34" stroke="#5fb4dc" stroke-width="3.4" fill="none" stroke-linecap="round"/><path d="M-14 4H2M-6 10H8M46 68H58M-68-20H-56" stroke="#a6dcf2" stroke-width="1.8" stroke-linecap="round" opacity=".8"/>';
      if (stage >= 4) s += [[-58, -50], [-48, -64], [-12, -62], [40, -60], [50, -56], [40, 16], [50, 10], [76, 14], [-66, 26], [-34, 24], [-34, 48], [4, 82], [20, 78]].map(([x, y]) => `<path d="M${x} ${y - 8}l5 8h-10z" fill="#3a8455"/><path d="M${x} ${y - 8}l5 8h-5z" fill="#2f7048"/>`).join('');
      if (total >= 10) s += '<path d="M-44-74Q-26-62-10-67T18-66T44-74L34-92H-34Z" fill="#f3f8fc"/><path d="M-40 74Q-22 64-4 68T38 73L30 92H-30Z" fill="#f3f8fc"/>';
      if (total >= 25) s += '<path d="M-60-46Q-34-58-16-46T22-54Q46-62 58-56M-14-46Q2-22 34 8Q52 20 74 22M-60 28Q-44 34-34 42" stroke="#f6e6bd" stroke-width="1.700" stroke-dasharray="4 2.500" fill="none" stroke-linecap="round" opacity=".9"/>';
      if (total >= 120) s += [[-66, -46], [-44, -56], [-24, -66], [12, -60], [46, -52], [56, -60], [60, 20], [70, 30], [52, 24], [-60, 36], [-46, 44], [-52, 22], [-8, 78], [24, 78]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r="1.400" fill="#ffe9a8"/>`).join('');
      if (total >= 21) s += [[-6, -50], [0, -56], [-14, -44], [26, -66], [33, -61], [36, 34], [44, 38], [-30, 36], [8, 74], [16, 70], [0, 86]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r="4.6" fill="url(#${id}glow)"/><rect x="${x - 1.3}" y="${y - 1.3}" width="2.6" height="2.6" fill="#ffe9a8"/>`).join('');
    }
    if (total >= 18) s += '<g fill="#fff" opacity=".6"><path d="M-80-14Q-74-22-64-18Q-56-26-46-18Q-38-20-36-13Q-52-8-80-10ZM16-20Q22-28 32-23Q42-30 50-21Q60-22 62-15Q40-11 16-15ZM-30 60Q-24 53-15 57Q-6 51 1 58Q9 57 10 63Q-8 67-30 64Z"/></g>';
    // 没扛住的那几次：先是个坑，过两天积成一片小湖
    m.craters.forEach((lake, i) => { const [x, y] = CRATER_AT[i]; s += `<g data-planet-crater="${lake ? 'lake' : 'pit'}"><ellipse cx="${x}" cy="${y}" rx="9" ry="5.600" fill="${lake ? '#d8c89a' : '#4d4a4a'}"/><ellipse cx="${x}" cy="${y + .6}" rx="6.800" ry="3.900" fill="${lake ? '#6cc3e6' : '#35322f'}"/></g>`; });
    for (const key of Object.keys(LAND_AT)) if (have.has(key)) { const [x, y, k] = LAND_AT[key]; s += `<g transform="translate(${x} ${y}) scale(${k})">${wrap(key, art(key, id))}</g>`; }
    if (total && G) s += `<g transform="translate(-8 -40) scale(.5)">${wrap('puff', puffSvg(13, id))}</g>`;
    return s;
  }
  // 星环：扛过一次想抽 = 一粒星尘；第 40 天起自己有一圈底子，穿上星环装扮也有。后半圈画在星球后面。
  function ringSvg(m, front) {
    const old = m.st.total >= 40, look = m.wear && m.wear.ring && m.wear.ring.v[0], n = Math.min(160, m.won) + (old ? 48 : 0);
    if (!n && !look) return '';
    const q = seeded(97), color = look && look[0] === '#' ? look : '', paint = (c) => c ? ` style="stroke:${c}"` : '';
    const line = (rx, ry, w, opacity, c) => `<path d="M${-rx} 0A${rx} ${ry} 0 0 ${front ? 0 : 1} ${rx} 0" stroke-width="${w}" opacity="${opacity}"${paint(c)}/>`;
    let s = '<g class="pl-ring" transform="rotate(-16)">';
    if (look === 'rainbow') s += G.ringColors.map((c, i) => line(f1(130 - i * 2.6), f1(28.500 - i * .7), 2.6, .9, c)).join('');
    else if (look === 'double') s += line(132, 30, 2.2, .85, '#e8c98a') + line(116, 23, 3.6, .55, '#e8c98a');
    else {
      s += line(126, 27, look ? 2.6 : old ? 1.4 : .8, look ? .9 : old ? .55 : .35, color);
      if (old || look) s += line(115, 23, 3, look ? .45 : .2, color);
    }
    for (let i = 0; i < n; i++) { const t = q() * 6.283, k = .93 + q() * .13, z = 1 + q() * 1.5, y = Math.sin(t); if ((y > 0) === front) s += `<circle cx="${f1(Math.cos(t) * 124 * k)}" cy="${f1(y * 26 * k)}" r="${f1(z)}"/>`; }
    return s + '</g>';
  }
  // 烟：第一周慢慢散。
  function fogSvg(m, id) {
    if (m.fog < .03) return '';
    const q = seeded(23), n = Math.round(5 + m.fog * 17);
    let s = `<g class="pl-fog" opacity="${(.4 + m.fog * .6).toFixed(2)}">`;
    for (let i = 0; i < n; i++) {
      const t = i / n * 6.283 + q() * .6, d = 44 + q() * 50, rx = 27 + q() * 17, ry = 20 + q() * 12;
      if (m.st.total && Math.sin(t) < -.55) continue;   // 长了东西以后，头顶那一片总是先散开
      s += `<ellipse cx="${f1(Math.cos(t) * d)}" cy="${f1(Math.sin(t) * d * .86)}" rx="${f1(rx)}" ry="${f1(ry)}" fill="url(#${id}fg)"/>`;
    }
    return s + '</g>';
  }

  // ===== 算 =====
  const smoke = () => (STATE.deck && STATE.deck.smoke) || {};
  const round1 = (n) => Math.round(n * 10) / 10;
  const yuan = (n) => '¥' + round1(n).toLocaleString('en-US', { maximumFractionDigits: 1 });
  function dayNumOf(key) { const t = parseDayKey(key); return t ? dayNum(t.y, t.m, t.d) : 0; }

  function model() {
    const raw = smoke(), today = todayNum(), set = smokeDaySet(), st = smokeStats(set, today), cfg = smokeConfig();
    const cravings = Array.isArray(raw.cravings) ? raw.cravings : [], got = Array.isArray(raw.got) ? raw.got : [];
    const total = st.total, items = CAT.items.slice(0, total), start = dayNumOf(raw.start);
    const avoided = cfg.cpd ? total * cfg.cpd : null;
    const each = cfg.cpd && cfg.price ? cfg.price / cfg.cpp : 0, saved = each ? round1(avoided * each) : null;
    const m = { today, set, st, cfg, cravings, got, items, avoided, each, saved, start,
      stars: Math.max(0, total - CAT.items.length), won: cravings.filter(c => c.ok).length, lost: cravings.filter(c => !c.ok),
      wait: start > today && !st.streak ? start - today : 0, stage: CAT.stages.filter(s => s.days <= total).pop() || null,
      nextStage: CAT.stages.find(s => s.days > total) || null };
    m.eggs = eggsOf(m);
    if (G) G.extend(m); else Object.assign(m, { wear: {}, reached: 0, minutes: 0, since: '' });
    // 一样东西都没长的时候是满烟，每到一站散开一些；长了东西以后一周散完。
    m.fog = total ? Math.max(0, 1 - total / 7) : Math.max(.16, 1 - m.reached * .07);
    m.craters = m.lost.slice(-CRATER_AT.length).map(c => today - dayNumOf(String(c.at).slice(0, 10)) >= 2);
    if (raw.goal) {
      const ready = saved === null ? null : round1(Math.max(0, saved - got.reduce((sum, g) => sum + g.price, 0))), lack = ready === null ? null : Math.max(0, raw.goal.price - ready);
      m.goal = { name: raw.goal.name, price: raw.goal.price, ready, reached: lack === 0, daysLeft: lack && each ? Math.ceil(lack / (each * cfg.cpd)) : 0 };
    } else m.goal = null;
    return m;
  }
  function eggsOf(m) {
    const has = new Set(), days = Array.from(m.set).sort((a, b) => a - b);
    let run = 0, runs = 0, prev = NaN;
    for (const n of days) {
      const t = dayOf(n);
      if (n === prev + 1) run++; else { run = 1; runs++; }
      prev = n;
      if (t.w === 1) has.add('sunrise');
      if (t.w === 0 && m.set.has(n - 1)) has.add('camp');
      if (t.m === 1 && t.d === 1 && m.set.has(n - 1)) has.add('firework');
      if (runs > 1 && run >= 7) has.add('stump');
    }
    if (m.won >= 10) has.add('shield');
    if (m.saved >= 1000) has.add('piggy');
    if (m.avoided >= 1000) has.add('stele');
    return CAT.eggs.map(x => x.key).filter(k => has.has(k));
  }
  // 最近一个无烟日长出来的东西（图鉴长满以后是一颗星星）。
  function latest(m) {
    const total = m.st.total;
    if (!total || !CAT.items.length) return null;
    if (total <= CAT.items.length) return CAT.items[total - 1];
    const n = total - CAT.items.length;
    return { key: '', name: '星星', did: `点亮第 ${n} 颗星星`, say: CAT.stars[(n - 1) % CAT.stars.length] || '' };
  }
  function ariaText(m) {
    if (!m.st.total) return m.reached ? `戒烟星球：到了第 ${m.reached} 站，${CAT.stops[m.reached - 1].did}` : '戒烟星球：还裹在烟里，烟里有双眼睛';
    return `戒烟星球：长了 ${m.items.length} 样东西${m.stars ? `、点亮 ${m.stars} 颗星星` : ''}，最近一样是${latest(m).name}`;
  }

  // ===== 星球日记 =====
  // 点到星球上的东西时先说它的话；数据一变就回到今天的日记。
  let tapped = null;
  function diary(m) {
    const last = latest(m), lastDay = m.set.size ? Math.max(...m.set) : 0, ago = m.today - lastDay, stop = m.clock && m.reached && !m.st.done ? CAT.stops[m.reached - 1] : null;
    if (stop) return { head: stop.did + '。', text: stop.say, more: stop.body ? `身体也有动静：${stop.body}。` : '' };
    if (!m.st.total) {
      if (m.clock) return { head: m.start === m.today && !smoke().last ? '就是今天，一根不抽。' : '它听见你把烟灭了。', text: '20 分钟后到第一站，它会给你看点东西。' };
      if (m.wait) return { head: '烟里有双眼睛在看你。', text: m.wait === 1 ? '明天零点开始，一根不抽，第一站在 0:20。' : '到了那天不抽，第一株芽就会冒出来。' };
      if (m.start === m.today) return { head: '就是今天，一根不抽。', text: '第一株芽等着冒出来。' };
      if (m.start) return { head: `约好的日子过去 ${m.today - m.start} 天了。`, text: '它没生气，还在等。改个日子也行。' };
      return { head: '烟里有双眼睛在看你。', text: '选个日子开始，或者今天就不抽。' };
    }
    if (ago > 1) return { head: `${last.name === '星星' ? '星星们' : last.name}还在等你。`, text: m.wait ? `长出来的都还在，约好的日子还有 ${m.wait} 天。` : '断了不要紧，长出来的都还在。今天接着来？' };
    const when = ago === 0 ? '今天' : '昨天', stage = ago === 0 && CAT.stages.find(s => s.days === m.st.total);
    const body = ago === 0 && SMOKE_HEALTH_TIPS.find(([d]) => d === m.st.streak);
    return { head: `${when}${last.did}。`, text: last.say, more: [stage ? `${stage.name}，你现在是「${stage.title}」。` : '', body ? `身体也有动静：${body[1]}。` : ''].filter(Boolean).join('') };
  }
  function sayHtml(line) { return `<b>${e(line.head)}</b>${e(line.text)}${line.more ? `<small>${e(line.more)}</small>` : ''}`; }
  function lineOf(key) {
    if (key === 'puff') return { head: CAT.puff.name + '：', text: CAT.puff.lines[Math.floor(Math.random() * CAT.puff.lines.length)] };
    if (key === 'pal') { const pal = model().wear.pal; return pal ? { head: pal.name + '：', text: pal.say } : null; }
    const item = CAT.items.concat(CAT.eggs).find(i => i.key === key);
    return item ? { head: item.name + '：', text: item.say } : null;
  }

  // ===== 卡片 =====
  // had：上次画的时候已经有的东西；这次多出来的弹一下。第一次画（刚打开页面）不弹。
  const VIEW = { sig: '', rot: 0, had: null, drag: null };
  const ROCKET = '<path d="M-9 0Q-15-2.600-19 0Q-15 2.600-9 0Z" fill="#ff9d4a"/><path d="M-9-4H1Q9-3 11 0Q9 3 1 4H-9Z" fill="#eef2f8" stroke="#8b97ab" stroke-width=".7"/><circle cx="2" r="1.900" fill="#4a79b5"/><path d="M-9-4L-13-8H-6L-3-4ZM-9 4L-13 8H-6L-3 4Z" fill="#e2604f"/>';
  function trackSvg(k) {
    const x = (t) => 24 + t * 240, y = (t) => 24 - Math.sin(t * Math.PI) * 13, line = (to) => { let d = ''; for (let i = 0; i <= 24; i++) { const t = to * i / 24; d += (i ? 'L' : 'M') + f1(x(t)) + ' ' + f1(y(t)); } return d; };
    const at = Math.min(.9, Math.max(0, k)), turn = Math.atan2(y(at + .02) - y(at), x(at + .02) - x(at)) * 57.3;
    return `<svg viewBox="0 0 288 34" aria-hidden="true"><path class="pl-path" d="${line(1)}"/><path class="pl-flown" d="${line(at || .001)}"/><g transform="translate(${f1(x(at))} ${f1(y(at))}) rotate(${f1(turn)})">${ROCKET}</g><g transform="translate(272 27)">${RIM_ART.gift}</g></svg>`;
  }
  function trackHtml(m) {
    const g = m.goal;
    if (!g) return `<button type="button" class="planet-goal is-empty" data-planet-act="goal"><span class="planet-goal-line"><b>${m.saved ? `已经省下 ${yuan(m.saved)}` : '省下的烟钱推着火箭飞'}</b><span>想买点什么 ›</span></span></button>`;
    if (g.ready === null) return `<button type="button" class="planet-goal" data-planet-act="goal">${trackSvg(0)}<span class="planet-goal-line"><b>${e(g.name)}</b><span>填上烟价就能起飞 ›</span></span></button>`;
    if (g.reached) return `<div class="planet-goal is-there">${trackSvg(1)}<span class="planet-goal-line"><b>${e(g.name)}到了！</b><button type="button" class="btn sm" data-planet-act="claim">领回来</button></span></div>`;
    return `<button type="button" class="planet-goal" data-planet-act="goal" title="改目标或烟价">${trackSvg(g.ready / g.price)}<span class="planet-goal-line"><b>${e(g.name)}</b><span>${yuan(g.ready)} / ${yuan(g.price)} · ${m.st.total ? '还差' : '坚持'} ${g.daysLeft} 天${m.st.total ? '' : '就能买'}</span></span></button>`;
  }
  function startText(n) { const t = dayOf(n); return `${t.m} 月 ${t.d} 日`; }

  // renderSmoke() 画完打卡和热力图以后调这里。
  function renderCard() {
    const m = model(), sig = JSON.stringify([m.today, smokeSig(), tapped]);
    if (sig === VIEW.sig) return;
    VIEW.sig = sig;
    const now = m.items.map(i => i.key).concat(m.eggs), pop = VIEW.had ? now.filter(k => !VIEW.had.has(k)) : [];
    VIEW.had = new Set(now);
    VIEW.model = m;
    el('planetStage').hidden = false;
    el('planetStage').innerHTML = planetSvg(m, { rot: VIEW.rot, pop });
    el('planetDex').textContent = `图鉴 ${m.items.length}/${CAT.items.length} ›`;
    el('planetSay').hidden = false;
    el('planetSay').innerHTML = sayHtml(tapped || diary(m));
    el('planetTrack').hidden = false;
    el('planetTrack').innerHTML = trackHtml(m);
    heroText(m);
    $('smokeBox').classList.toggle('is-waiting', !!m.wait);
    el('planetTitle').textContent = m.stage && !m.wait ? m.stage.title : '';
    const startBtn = el('planetStart');
    startBtn.hidden = !(m.wait || !m.st.total) || !!m.since;
    startBtn.textContent = m.wait ? `${startText(m.start)} · 改日子` : m.start ? '改个日子 ›' : '选个开始日 ›';
    $('smokeSub').hidden = !startBtn.hidden;
    if (m.wait && !m.st.done) $('smokeCheckText').textContent = '今天就开始';
    el('cravingBtn').hidden = false;
    el('planetMore').hidden = false;
    el('planetAvoided').textContent = !m.avoided ? '' : `少抽 ${m.avoided.toLocaleString('en-US')} 根`;
    if (G) G.render(m);
    if (G && !el('planetLastBtn').hidden) $('smokeSub').hidden = true;
    if (el('planetModal').classList.contains('show')) renderDex();
  }
  // 大字：没开始时倒数，前 72 小时是几小时几分没抽，之后是连续天数。
  function heroText(m) {
    const hour = Math.floor(m.minutes / 60), rest = m.minutes % 60;
    $('smokeStreak').textContent = String(m.wait || (m.clock ? hour || rest : m.st.streak));
    el('smokeUnit').textContent = m.wait ? '天后开始' : !m.clock ? '天连续' : hour ? `小时${rest ? ` ${rest} 分` : ''}没抽` : '分钟没抽';
  }
  // 每分钟一次（页面的 deckTick）：平时只换几个字，到站了才重画整张卡片并说一声。
  function tick() {
    const before = VIEW.model;
    if (!G || !before || !before.since || deckLocked() || $('smokeBox').hidden) return;
    const m = model();
    if (m.reached !== before.reached || m.clock !== before.clock) {
      const stop = m.reached > before.reached ? CAT.stops[m.reached - 1] : null;
      redraw();
      if (stop && !G.celebrate(before, '', `到站「${stop.name}」：${stop.did}`)) toast(`到站「${stop.name}」：${stop.did}，+${m.exp - before.exp} 经验`, 'ok');
      return;
    }
    heroText(m);
    G.tick(m);
  }
  function reset() { VIEW.sig = ''; tapped = null; }
  function redraw() { reset(); SMOKE.sig = ''; renderSmoke(); renderDeckTabs(deckOrder(), deckOpenId()); }

  // 打卡成功以后返回提示条要说的话；升级、得了成就、星球变样时改弹「今天的收获」，返回 null。
  // before 是打卡前的 model()，head 是弹窗标题；补记过去的日子不给 head：只提示一句 lead，不打断接着补。
  function grew(before, head, lead) {
    const m = model(), fresh = m.eggs.filter(k => !before.eggs.includes(k)), more = m.st.total > before.st.total;
    if (G && G.celebrate(before, head, lead)) return null;
    if (fresh.length && !G) toast('彩蛋出现了：' + fresh.map(k => CAT.eggs.find(x => x.key === k).name).join('、'), 'ok');
    const stage = more && CAT.stages.find(s => s.days === m.st.total), news = stage ? `星球变样了：${stage.name}` : more && latest(m) ? `星球上${latest(m).did}` : '';
    return news + (G && m.exp > before.exp ? `，+${m.exp - before.exp} 经验` : '');
  }
  // 标签条、折起来的标题行上那句话；没开始又约了日子时报倒数，前 72 小时报几小时没抽。
  function summary() { const m = model(); return m.wait ? `还有 ${m.wait} 天` : !m.clock ? '' : m.minutes < 60 ? `${m.minutes} 分钟` : `${Math.floor(m.minutes / 60)} 小时`; }

  // ===== 愿望 =====
  async function claim() {
    const g = model().goal;
    if (!g || !g.reached || SMOKE.busy) return;
    SMOKE.busy = true;
    const before = model(), data = await deckApi('/api/deck/smoke/claim', 'PUT', { name: g.name, date: dayKey(todayNum()) });
    SMOKE.busy = false;
    if (!(data.ok && data.deck)) { toast('没领到：' + (data.error || '网络错误'), 'err'); return; }
    STATE.deck = data.deck;
    redraw();
    const news = `「${g.name}」是你戒烟省出来的，放在星球上当纪念了`;
    if (!(G && G.celebrate(before, '', news))) toast(news, 'ok');
  }

  // ===== 转星球、点星球 =====
  // 横着拖 = 转；几乎没动 = 点：点到东西听它说话，点到别处换一个住户说。
  function bindGlobe(box, onSay) {
    if (!box) return;
    box.addEventListener('pointerdown', (ev) => {
      if (ev.button) return;
      VIEW.drag = { box, id: ev.pointerId, x: ev.clientX, y: ev.clientY, from: VIEW.rot, moved: false };
    });
    box.addEventListener('pointermove', (ev) => {
      const d = VIEW.drag;
      if (!d || d.box !== box || d.id !== ev.pointerId) return;
      const dx = ev.clientX - d.x;
      if (!d.moved && Math.abs(dx) < 6) return;
      if (!d.moved) { d.moved = true; try { box.setPointerCapture(ev.pointerId); } catch (_) { /* 指针已经抬起 */ } }
      VIEW.rot = (d.from + dx * .55) % 360;
      const body = box.querySelector('[data-planet-body]');
      if (body) body.setAttribute('transform', `rotate(${f1(VIEW.rot)})`);
    });
    const end = (ev) => {
      const d = VIEW.drag;
      if (!d || d.box !== box) return;
      VIEW.drag = null;
      if (d.moved || ev.type === 'pointercancel' || Math.abs(ev.clientY - d.y) > 10) return;
      const hit = ev.target.closest && ev.target.closest('[data-planet-item], [data-planet-gift]'), m = model();
      let line = null;
      if (hit && hit.dataset.planetGift !== undefined) { const g = m.got.slice(-GIFT_AT.length)[Number(hit.dataset.planetGift)]; line = g && { head: g.name + '：', text: `戒烟省下 ${yuan(g.price)} 换来的。` }; }
      else if (hit) line = lineOf(hit.dataset.planetItem);
      else if (m.items.length) line = lineOf(m.items[Math.floor(Math.random() * m.items.length)].key);
      if (line) onSay(line);
    };
    box.addEventListener('pointerup', end);
    box.addEventListener('pointercancel', end);
  }

  // ===== 图鉴 =====
  function hoursText(m) {
    const all = m.cravings;
    if (all.length < 8) return '';
    const by = new Array(24).fill(0);
    for (const c of all) by[Number(String(c.at).slice(11, 13))]++;
    let best = 0;
    for (let h = 1; h < 24; h++) if (by[h] + by[(h + 1) % 24] > by[best] + by[(best + 1) % 24]) best = h;
    return `最容易想抽：${best}–${(best + 2) % 24 || 24} 点`;
  }
  const DEX_TABS = [['planet', '星球'], ['medals', '成就'], ['wear', '装扮'], ['folk', '住户']];
  const DEX = { tab: 'planet' };
  function renderDex() {
    const m = model(), box = el('planetDexBody'), tab = G ? DEX.tab : 'planet';
    const cell = (x, on, i) => on
      ? `<button type="button" class="dex-cell" data-dex="${x.key}" title="${e(x.name)}">${iconSvg(x.key)}<span>${e(x.name)}</span></button>`
      : `<div class="dex-cell is-locked" title="第 ${i + 1} 个无烟日才知道">${iconSvg(x.key)}<span>？？？</span></div>`;
    const facts = [`最长连续 ${m.st.best} 天`, m.saved ? `一共省下 ${yuan(m.saved)}` : '', m.cravings.length ? `扛过 ${m.won} 次 · 没扛住 ${m.lost.length} 次` : '', hoursText(m), m.stars ? `点亮 ${m.stars} 颗星星` : ''].filter(Boolean);
    const keep = box.scrollTop;
    el('planetDexTabs').hidden = !G;
    el('planetDexTabs').innerHTML = DEX_TABS.map(([key, name]) => `<button type="button" data-dex-tab="${key}" class="${key === tab ? 'active' : ''}" aria-pressed="${key === tab}">${name}${key === 'wear' && m.boxes ? ` +${m.boxes}` : ''}</button>`).join('');
    el('planetDexGlobe').hidden = el('planetDexSay').hidden = tab === 'medals';
    el('planetDexGlobe').innerHTML = planetSvg(m, { rot: VIEW.rot });
    el('planetDexSay').innerHTML = sayHtml(tapped || diary(m));
    if (tab === 'medals' || tab === 'wear') { box.innerHTML = tab === 'medals' ? G.medalsHtml(m) : G.wearHtml(m); box.scrollTop = keep; return; }
    const road = `
      <ol class="dex-road">${CAT.stages.map(s => `<li class="${s.days <= m.st.total ? 'is-on' : ''}"><b>${s.days} 天</b><span>${e(s.title)}</span><small>${s.days <= m.st.total ? e(s.name) : `还差 ${s.days - m.st.total} 天`}</small></li>`).join('')}</ol>
      <p class="dex-facts">${facts.map(t => `<span>${e(t)}</span>`).join('')}</p>
      <p class="dex-body-tip">${m.st.streak ? '身体：' + e(smokeHealthTip(m.st.streak)) : ''}</p>`;
    const folk = `
      <h4 class="dex-head">住户<span>${m.items.length} / ${CAT.items.length}</span></h4>
      <div class="dex-grid">${CAT.items.map((x, i) => cell(x, i < m.items.length, i)).join('')}</div>
      <h4 class="dex-head">彩蛋<span>${m.eggs.length} / ${CAT.eggs.length}</span></h4>
      <ul class="dex-eggs">${CAT.eggs.map(x => { const on = m.eggs.includes(x.key); return `<li class="${on ? '' : 'is-locked'}"><i>${iconSvg(x.key)}</i><div><b>${on ? e(x.name) : '？？？'}</b><span>${e(on ? x.say : x.hint)}</span></div></li>`; }).join('')}</ul>
      ${m.got.length ? `<h4 class="dex-head">戒烟省出来的<span>${yuan(m.got.reduce((sum, g) => sum + g.price, 0))}</span></h4><ul class="dex-got">${m.got.slice().reverse().map(g => `<li><b>${e(g.name)}</b><span>${yuan(g.price)}${g.date ? ' · ' + e(g.date) : ''}</span></li>`).join('')}</ul>` : ''}`;
    box.innerHTML = !G ? road + folk : tab === 'folk' ? folk : road;
    box.scrollTop = keep;
  }
  function openDex(tab) {
    if (deckLocked()) return;
    tapped = null;
    DEX.tab = tab || 'planet';
    renderDex();
    el('planetModal').classList.add('show');
    el('planetDexBody').scrollTop = 0;
    el('planetClose').focus();
  }

  // ===== 烟头陨石：撑住 3 分钟 =====
  // 吸 4 秒护盾撑大、把陨石顶出去，呼 6 秒护盾收回来，陨石越烧越小。按时钟算，切到后台再回来也对得上。
  // 撑满 3 分钟自动记一次「扛过去了」（人可能已经走开了）；at 是这一次的主键，改口「还是抽了」会改掉同一条。
  // 手闲就敲陨石：敲一下掉一块，每 30 秒亮一格。敲不敲都算扛过去，只多一个数和一枚成就。
  const CRAVING = { at: '', from: 0, timer: 0, phase: '', state: '', saved: null, lock: null, hit: 0 };
  const CRAVING_TIPS = ['或者先去倒杯水，它等你。', '站起来走两步，陨石不会趁机加速。', '开窗，闻一下外面的风。', '洗个手，手就没空夹烟了。', '给谁发条消息，说你在挡陨石。', '看看星球上住了谁，点它们会说话。'];
  const METEOR = '<svg viewBox="-24 -14 126 28" aria-hidden="true"><path d="M16-9Q70-13 98-4Q70 2 98 9Q60 8 16 9Z" fill="#ff9d4a" opacity=".35"/><path d="M14-6Q50-8 72 0Q50 7 14 6Z" fill="#ffd977" opacity=".6"/><rect x="-17" y="-6" width="15" height="12" rx="2" fill="#ff6a3d"/><rect x="-19" y="-5" width="5" height="10" rx="2" fill="#6d6a6a"/><rect x="-3" y="-6" width="19" height="12" fill="#f3efe7"/><rect x="13" y="-6" width="12" height="12" rx="2" fill="#d99a52"/><path d="M-10-2L-7-3M-9 2L-5 1" stroke="#ffd977" stroke-width="1.4"/></svg>';
  function hitMeteor() {
    if (CRAVING.state !== 'on') return;
    CRAVING.hit = Math.min(9999, CRAVING.hit + 1);
    el('cravingHits').textContent = `敲下 ${CRAVING.hit} 块`;
    shrinkMeteor();
    if (navigator.vibrate) navigator.vibrate(8);
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const spark = document.createElement('i');
    spark.className = 'craving-spark';
    spark.style.setProperty('--dx', `${Math.round(Math.random() * 70 - 50)}px`);
    spark.style.setProperty('--dy', `${Math.round(Math.random() * 60 - 10)}px`);
    spark.addEventListener('animationend', () => spark.remove());
    el('cravingSky').appendChild(spark);
  }
  function shrinkMeteor() { el('cravingSky').style.setProperty('--craving-size', Math.max(.28, 1 - (Date.now() - CRAVING.from) / CRAVING_MS * .5 - Math.min(.24, CRAVING.hit * .003)).toFixed(2)); }
  function stamp() { const t = CAL.now(), p = (n) => String(n).padStart(2, '0'); return `${dayKey(todayNum())}T${p(t.getHours())}:${p(t.getMinutes())}:${p(t.getSeconds())}`; }
  function openCraving() {
    if (deckLocked()) return;
    Object.assign(CRAVING, { at: stamp(), from: Date.now(), phase: '', state: 'on', saved: null, hit: 0 });
    el('cravingHits').textContent = '手闲就敲它';
    el('cravingPips').innerHTML = '<i></i>'.repeat(6);
    el('cravingGlobe').innerHTML = planetSvg(model(), { rot: VIEW.rot });
    el('cravingMeteor').innerHTML = METEOR;
    el('cravingSky').className = 'craving-sky';
    el('cravingTitle').textContent = '撑住 3 分钟';
    el('cravingWon').textContent = '扛过去了';
    el('cravingLost').hidden = false;
    el('cravingModal').classList.add('show');
    el('cravingWon').focus();
    try { if (navigator.wakeLock) navigator.wakeLock.request('screen').then(l => { if (CRAVING.state === 'on') CRAVING.lock = l; else l.release(); }).catch(() => {}); } catch (_) { /* 不支持就算了：屏幕会按平时的时间熄 */ }
    stepCraving();
  }
  function stopCraving() {
    clearTimeout(CRAVING.timer);
    CRAVING.state = '';
    if (CRAVING.lock) { CRAVING.lock.release().catch(() => {}); CRAVING.lock = null; }
  }
  function stepCraving() {
    if (CRAVING.state !== 'on') return;
    if (!el('cravingModal').classList.contains('show')) { stopCraving(); return; }   // 点了 ✕ 或 Esc：不记
    const gone = Date.now() - CRAVING.from, left = Math.max(0, CRAVING_MS - gone), sec = Math.ceil(left / 1000);
    el('cravingTime').textContent = `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`;
    if (!left) { finishCraving(true, true); return; }
    const pips = el('cravingPips').children, half = Math.floor(gone / 30000);
    for (let i = 0; i < pips.length; i++) pips[i].classList.toggle('is-on', i < half);
    const beat = gone % 10000, phase = beat < 4000 ? 'in' : 'out', key = phase + Math.floor(gone / 10000);
    if (key !== CRAVING.phase) {
      CRAVING.phase = key;
      const sky = el('cravingSky');
      sky.style.setProperty('--craving-beat', (phase === 'in' ? 4000 - beat : 10000 - beat) + 'ms');
      shrinkMeteor();
      sky.classList.toggle('is-in', phase === 'in');
      el('cravingBreath').textContent = phase === 'in' ? '吸气，把护盾撑大' : '慢慢呼气，稳住';
      el('cravingTip').textContent = CRAVING_TIPS[Math.floor(gone / 30000) % CRAVING_TIPS.length];
    }
    CRAVING.timer = setTimeout(stepCraving, 200);
  }
  // 回 [新的 model, 这一次得了什么]；没存上回 null。
  async function saveCraving(ok) {
    const before = model(), data = await deckApi('/api/deck/smoke/craving', 'PUT', { at: CRAVING.at, ok, hit: CRAVING.hit });
    if (!(data.ok && data.deck)) { toast('没记上：' + (data.error || '网络错误'), 'err'); return null; }
    STATE.deck = data.deck;
    redraw();
    const m = model(), best = (before.values && before.values.hits) || 0;
    return [m, !G ? '' : [`+${m.exp - before.exp} 经验`, ok && CRAVING.hit ? `敲下 ${CRAVING.hit} 块${CRAVING.hit > best ? '，新纪录' : ''}` : '', G.gainText(before, m)].filter(Boolean).join(' · ')];
  }
  // full：撑满了 3 分钟；否则是自己提前点的「扛过去了」。
  async function finishCraving(ok, full) {
    if (CRAVING.saved === ok) { el('cravingModal').classList.remove('show'); return; }
    clearTimeout(CRAVING.timer);
    if (CRAVING.state === 'saving') return;
    CRAVING.state = 'saving';
    const saved = await saveCraving(ok), [m, news] = saved || [];
    if (!m) { CRAVING.state = 'end'; return; }   // 没存上：弹窗留着，再点一次就重试
    CRAVING.saved = ok;
    stopCraving();
    if (!ok) {
      el('cravingModal').classList.remove('show');
      toast(m.wait ? '砸出一个坑，过两天会积成一片小湖' : '砸出一个坑，计时从头开始。已经长出来的都还在');
      return;
    }
    el('cravingSky').className = 'craving-sky is-burnt';
    el('cravingGlobe').innerHTML = planetSvg(m, { rot: VIEW.rot });
    el('cravingTitle').textContent = full ? '3 分钟到了' : '扛过去了';
    el('cravingBreath').textContent = '它烧成了一粒星尘';
    el('cravingTip').textContent = `星环里现在有 ${m.won} 粒。${news}`;
    el('cravingHits').textContent = '';
    for (const pip of el('cravingPips').children) pip.classList.toggle('is-on', full || pip.classList.contains('is-on'));
    el('cravingWon').textContent = '收下';
    el('cravingLost').hidden = !full;
  }

  // ===== 接线 =====
  function act(name) {
    if (name === 'goal') openSmokeCfg('smokeGoalInput');
    else if (name === 'start') openSmokeCfg('smokeStartInput');
    else if (name === 'claim') claim();
  }
  function bind(id, type, fn) { const node = el(id); if (node) node.addEventListener(type, fn); }
  bind('planetDex', 'click', () => openDex());
  bind('planetDexTabs', 'click', (ev) => {
    const btn = ev.target.closest('[data-dex-tab]');
    if (!btn) return;
    DEX.tab = btn.dataset.dexTab;
    renderDex();
    el('planetDexBody').scrollTop = 0;
    el('planetDexTabs').querySelector('.active').focus();
  });
  bind('planetClose', 'click', () => el('planetModal').classList.remove('show'));
  bind('planetStart', 'click', () => act('start'));
  bind('planetTrack', 'click', (ev) => { const btn = ev.target.closest('[data-planet-act]'); if (btn) act(btn.dataset.planetAct); });
  bind('planetDexBody', 'click', (ev) => {
    const btn = ev.target.closest('[data-dex]'), line = btn && lineOf(btn.dataset.dex);
    if (line) el('planetDexSay').innerHTML = sayHtml(line);
  });
  bind('cravingBtn', 'click', openCraving);
  bind('cravingSky', 'pointerdown', hitMeteor);
  bind('cravingMeteor', 'click', (ev) => { if (!ev.detail) hitMeteor(); });   // 键盘按的；手指和鼠标上面那句已经算过
  bind('cravingWon', 'click', () => finishCraving(true, false));
  bind('cravingLost', 'click', () => finishCraving(false, false));
  bind('cravingClose', 'click', () => el('cravingModal').classList.remove('show'));
  // 3 分钟里误碰一下遮罩就关掉太冤：这个弹窗只认按钮和 Esc（比页面的通用处理先注册）。
  bind('cravingModal', 'click', (ev) => { if (ev.target.id === 'cravingModal') ev.stopImmediatePropagation(); });
  bindGlobe(el('planetStage'), (line) => { tapped = line; VIEW.sig = ''; renderCard(); });
  bindGlobe(el('planetDexGlobe'), (line) => { el('planetDexSay').innerHTML = sayHtml(line); });

  return { renderCard, redraw, reset, tick, grew, summary, model, iconSvg, openDex, openCraving, planetSvg, diary, eggsOf };
})();
