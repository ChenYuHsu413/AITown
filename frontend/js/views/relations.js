// Relationships window: what is going on between people right now (who is with whom,
// who is drawn to whom, who has fallen out, and which way each bond has moved this
// week), a town-wide directed matrix heatmap (one axis at a time) and,
// for any two residents, both directions' three-axis curves over the days, with the
// pair's major/notable beats marked (click -> that day in the chronicle).
import {store, nav, getJSON} from '../store.js';
import {agentName, beatShort, fmtDay, presentIds, allIds, statusOf, STAGE_ZH, BOND_ZH, SITUATION_ZH} from '../names.js';
import {Avatar, AXES, fmtDelta, Icon, tokenHex} from '../ui.js';

// Heatmap: single-hue sequential ramps from tokens.css (validated as ordinal ramps:
// monotone lightness, light end >= 2:1 on both papers). Cool for friendship/trust,
// warm for conflict; values interpolate between the five steps.
const MATRIX_AXES = [...AXES, {key: 'romance', zh: '戀慕'}];   // romance has no daily history: matrix only
const hexRgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
let RAMPS = null;
const ramps = () => RAMPS || (RAMPS = {
  cool: [0, 1, 2, 3, 4].map(i => hexRgb(tokenHex(`--ramp-cool-${i}`))),
  warm: [0, 1, 2, 3, 4].map(i => hexRgb(tokenHex(`--ramp-warm-${i}`))),
});
function cellColor(axis, v) {
  if (v == null) return 'transparent';
  const r = ramps()[axis === 'conflict' || axis === 'romance' ? 'warm' : 'cool'], t = Math.max(0, Math.min(1, v / 100)) * 4;
  const i = Math.min(3, Math.floor(t)), f = t - i;
  return `rgb(${[0, 1, 2].map(k => Math.round(r[i][k] + (r[i + 1][k] - r[i][k]) * f)).join(',')})`;
}
// Two residents' identity colors can sit close (10 hues can't all clear the
// validator's all-pairs floor), so a pair whose colors are near in OKLab gets the
// second line dashed -- identity never rests on color alone (direct labels too).
const lin = x => (x /= 255) <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
function oklab(h) { const [r, g, b] = hexRgb(h).map(lin);
  const l = Math.cbrt(.4122214708*r+.5363325363*g+.0514459929*b), m = Math.cbrt(.2119034982*r+.6806995451*g+.1073969566*b), s = Math.cbrt(.0883024619*r+.2817188376*g+.6299787005*b);
  return [.2104542553*l+.793617785*m-.0040720468*s, 1.9779984951*l-2.428592205*m+.4505937099*s, .0259040371*l+.7827717662*m-.808675766*s]; }
const closeColors = (a, b) => { const p = oklab(tokenHex(`--r-${a}`)), q = oklab(tokenHex(`--r-${b}`));
  return Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]) * 100 < 15; };

// One small chart: an axis over days, both directions, beat days marked.
const Curve = {
  props: {axis: Object, series: Object, days: Array, beats: Array, a: String, b: String, width: Number, dashB: Boolean},
  emits: ['beat'],
  data: () => ({hover: null}),
  computed: {
    H: () => 150, padL: () => 30, padR: () => 54, padT: () => 16, padB: () => 22,
    ab() { return this.series.ab; }, ba() { return this.series.ba; },
    yr() {
      const vals = [...this.ab, ...this.ba].filter(v => v != null);
      let lo = Math.min(...vals), hi = Math.max(...vals);
      if (!vals.length) { lo = 0; hi = 100; }
      const mid = (lo + hi) / 2, span = Math.max(10, hi - lo + 4);
      lo = Math.max(0, mid - span / 2); hi = Math.min(100, lo + span); lo = Math.max(0, hi - span);
      return [lo, hi];
    },
    ticks() { const [lo, hi] = this.yr, s = (hi - lo) / 3; return [0, 1, 2, 3].map(i => Math.round(lo + s * i)); },
    xTicks() { const n = this.days.length, step = Math.max(1, Math.ceil(n / 8)); return this.days.filter((d, i) => i % step === 0); },
    pathAB() { return this.path(this.ab); }, pathBA() { return this.path(this.ba); },
    beatDays() { return [...new Set(this.beats.map(b => b.day))]; },
  },
  methods: {
    x(day) { const d0 = this.days[0], d1 = this.days[this.days.length - 1]; return this.padL + (d1 === d0 ? 0 : (day - d0) / (d1 - d0)) * (this.width - this.padL - this.padR); },
    y(v) { const [lo, hi] = this.yr; return this.padT + (1 - (v - lo) / (hi - lo)) * (this.H - this.padT - this.padB); },
    path(arr) { return arr.map((v, i) => `${i ? 'L' : 'M'}${this.x(this.days[i]).toFixed(1)},${this.y(v).toFixed(1)}`).join(''); },
    move(e) {
      const r = e.currentTarget.getBoundingClientRect(), px = (e.clientX - r.left) * this.width / r.width;
      let best = 0, bd = 1e9; this.days.forEach((d, i) => { const dd = Math.abs(this.x(d) - px); if (dd < bd) { bd = dd; best = i; } });
      this.hover = best;
    },
    tipLeft() { const x = this.x(this.days[this.hover]); return Math.min(x + 8, this.width - 150); },
    last(arr) { return arr[arr.length - 1]; },
    agentName, fmtDelta,
    d(arr, i) { return i > 0 ? arr[i] - arr[i - 1] : 0; },
  },
  template: `
  <div class="curve">
    <div class="curve-title">{{ axis.zh }}</div>
    <svg :viewBox="'0 0 ' + width + ' ' + H" :width="width" :height="H" @mousemove="move" @mouseleave="hover = null">
      <g class="grid">
        <g v-for="t in ticks" :key="t"><line :x1="padL" :x2="width - padR" :y1="y(t)" :y2="y(t)"/><text :x="padL - 4" :y="y(t) + 3" text-anchor="end">{{ t }}</text></g>
        <text v-for="d in xTicks" :key="'x' + d" :x="x(d)" :y="H - 6" text-anchor="middle">D{{ d }}</text>
      </g>
      <line v-for="d in beatDays" :key="'b' + d" class="beatline" :x1="x(d)" :x2="x(d)" :y1="padT" :y2="H - padB"/>
      <g v-for="d in beatDays" :key="'m' + d" class="bmark" @click="$emit('beat', d)">
        <title>第 {{ d }} 天的大事:點擊翻到鎮誌</title>
        <rect :x="x(d) - 8" :y="0" width="16" height="16" fill="transparent"/>
        <circle :cx="x(d)" :cy="padT - 4" r="4.5"/>
      </g>
      <path :d="pathBA" fill="none" :style="{stroke: 'var(--r-' + b + ')'}" stroke-width="2" stroke-linejoin="round" :stroke-dasharray="dashB ? '5 3' : null"/>
      <path :d="pathAB" fill="none" :style="{stroke: 'var(--r-' + a + ')'}" stroke-width="2" stroke-linejoin="round"/>
      <text class="dlabel" :x="width - padR + 4" :y="y(last(ab)) + 3">{{ agentName(a) }}→ {{ Math.round(last(ab)) }}</text>
      <text class="dlabel" :x="width - padR + 4" :y="y(last(ba)) + (Math.abs(y(last(ab)) - y(last(ba))) < 11 ? 14 : 3)">{{ agentName(b) }}→ {{ Math.round(last(ba)) }}</text>
      <g v-if="hover != null">
        <line class="cross" :x1="x(days[hover])" :x2="x(days[hover])" :y1="padT" :y2="H - padB"/>
        <circle :cx="x(days[hover])" :cy="y(ab[hover])" r="4" :style="{fill: 'var(--r-' + a + ')', stroke: 'var(--card)'}" stroke-width="2"/>
        <circle :cx="x(days[hover])" :cy="y(ba[hover])" r="4" :style="{fill: 'var(--r-' + b + ')', stroke: 'var(--card)'}" stroke-width="2"/>
      </g>
    </svg>
    <div v-if="hover != null" class="tip" :style="{left: tipLeft() + 'px'}">
      <b>第 {{ days[hover] }} 天</b><br>
      <i class="sw" :style="{background: 'var(--r-' + a + ')'}"></i>{{ agentName(a) }}→{{ agentName(b) }} {{ ab[hover].toFixed(1) }} <small>{{ fmtDelta(d(ab, hover)) }}</small><br>
      <i class="sw" :class="{dash: dashB}" :style="{background: 'var(--r-' + b + ')'}"></i>{{ agentName(b) }}→{{ agentName(a) }} {{ ba[hover].toFixed(1) }} <small>{{ fmtDelta(d(ba, hover)) }}</small>
    </div>
  </div>`,
};

export default {
  components: {Avatar, Curve, Icon},
  data: () => ({graph: null, axis: 'friendship', a: 'jiji', b: 'lengyue', hist: null, histErr: '', width: 600, showGone: false, allCrush: false}),
  setup: () => ({AXES, MATRIX_AXES}),
  computed: {
    store: () => store,
    // who the matrix shows: the people in town; the departed and the dead on request
    CAST() { return this.showGone ? allIds() : presentIds(); },
    goneCount() { return allIds().length - presentIds().length; },
    // ---- what is going on between people right now (state the rules settled)
    bonds() {
      const out = [];
      for (const e of (this.graph && this.graph.edges) || []) {
        const sa = e.stage_ab || 'none', sb = e.stage_ba || 'none', gone = statusOf(e.a) !== 'here' || statusOf(e.b) !== 'here';
        const tr = ((e.trend_ab || [0])[0] + (e.trend_ba || [0])[0]) / 2;
        const base = {a: e.a, b: e.b, trend: tr, gone, since: e.stage_day > 0 ? e.stage_day : 0, romance: Math.max(e.romance_ab, e.romance_ba)};
        const pairStage = [sa, sb].includes('partners') ? 'partners' : [sa, sb].includes('dating') ? 'dating' : '';
        if (pairStage) out.push({...base, rank: pairStage === 'partners' ? 0 : 1, cls: 'love', icon: pairStage === 'partners' ? 'ring' : 'heart',
          label: STAGE_ZH[pairStage] + (e.cohabit ? ' · 同住' : ''), text: `${agentName(e.a)} 和 ${agentName(e.b)}`});
        else if (sa === 'crushing' && sb === 'crushing') out.push({...base, rank: 2, cls: 'crush', icon: 'heart', label: '互有好感', text: `${agentName(e.a)} 和 ${agentName(e.b)}`, since: 0});
        else if (sa === 'crushing') out.push({...base, rank: 3, cls: 'crush', icon: 'heart', label: '暗戀', text: `${agentName(e.a)} → ${agentName(e.b)}`, romance: e.romance_ab, since: 0});
        else if (sb === 'crushing') out.push({...base, a: e.b, b: e.a, rank: 3, cls: 'crush', icon: 'heart', label: '暗戀', text: `${agentName(e.b)} → ${agentName(e.a)}`, romance: e.romance_ba, since: 0});
        else if (sa === 'ended' || sb === 'ended') out.push({...base, rank: 5, cls: 'ended', icon: 'heartoff', label: '已分手', text: `${agentName(e.a)} 和 ${agentName(e.b)}`});
        if (e.estranged) out.push({...base, rank: 4, cls: 'bad', icon: 'split', label: '鬧翻了', text: `${agentName(e.a)} 和 ${agentName(e.b)}`, since: e.estranged_day || 0, romance: 0});
      }
      return out.sort((x, y) => x.rank - y.rank || y.romance - x.romance);
    },
    settled() { return this.bonds.filter(m => m.cls !== 'crush'); },      // together, parted, fallen out
    crushes() { return this.bonds.filter(m => m.cls === 'crush'); },      // feelings nobody has acted on yet
    movers() {   // the directions whose friendship moved most over the last week
      const out = [];
      for (const e of (this.graph && this.graph.edges) || []) {
        if (statusOf(e.a) !== 'here' || statusOf(e.b) !== 'here') continue;
        for (const [from, to, t, v, bond] of [[e.a, e.b, e.trend_ab, e.friendship_ab, e.bond_ab], [e.b, e.a, e.trend_ba, e.friendship_ba, e.bond_ba]])
          if (t && Math.abs(t[0]) >= 1.5) out.push({from, to, d: t[0], v, bond: BOND_ZH[bond] || ''});
      }
      out.sort((x, y) => Math.abs(y.d) - Math.abs(x.d));
      return {up: out.filter(m => m.d > 0).slice(0, 6), down: out.filter(m => m.d < 0).slice(0, 6)};
    },
    edgeMap() {
      const m = {};
      for (const e of (this.graph && this.graph.edges) || []) { m[e.a + '|' + e.b] = [e, true]; m[e.b + '|' + e.a] = [e, false]; }
      return m;
    },
    days() {
      const last = Math.max(1, store.todayDay - 1);
      const first = this.hist && this.hist.history.length ? Math.max(0, Math.min(...this.hist.history.map(h => h.day)) - 1) : 0;
      const out = []; for (let d = first; d <= last; d++) out.push(d); return out;
    },
    series() {   // carry each direction's value forward over days nothing moved
      const res = {};
      for (const ax of AXES) res[ax.key] = {ab: this.carry(this.a, this.b, ax.key), ba: this.carry(this.b, this.a, ax.key)};
      return res;
    },
    dashB() { return this.a !== this.b && closeColors(this.a, this.b); },
    rampCss() { return `linear-gradient(90deg,${cellColor(this.axis, 0)},${cellColor(this.axis, 50)},${cellColor(this.axis, 100)})`; },
    beatList() {
      return ((this.hist && this.hist.beats) || []).map(b => ({...b, s: beatShort(b)}));
    },
  },
  watch: {
    a() { this.loadHist(); }, b() { this.loadHist(); },
    'store.relPair'(p) { if (p) this.setPair(p); },
    'store.digestsVersion'() { this.loadHist(); },
    CAST: {handler(c) {   // the two picked must be people the matrix shows
      if (!c.includes(this.a)) this.a = c[0] || this.a;
      if (!c.includes(this.b) || this.b === this.a) this.b = c.find(x => x !== this.a) || this.b;
    }, immediate: true},
  },
  created() {
    if (store.relPair) { this.a = store.relPair[0]; this.b = store.relPair[1]; }
    this.loadGraph(); this.loadHist();
    this.timer = setInterval(this.loadGraph, 10000);
  },
  mounted() {
    this.ro = new ResizeObserver(() => { const el = this.$refs.curves; if (el) this.width = Math.max(260, el.clientWidth); });
    this.ro.observe(this.$refs.curves);
  },
  beforeUnmount() { clearInterval(this.timer); this.ro && this.ro.disconnect(); },
  methods: {
    agentName, fmtDay,
    setPair(p) { this.a = p[0]; this.b = p[1]; },
    async loadGraph() { try { this.graph = await getJSON('/api/relationships'); } catch (e) {} },
    async loadHist() {
      if (!this.a || !this.b || this.a === this.b) { this.hist = null; return; }
      const a = this.a, b = this.b;
      try { const d = await getJSON(`/api/relationship_history?a=${a}&b=${b}`); if (a === this.a && b === this.b) { this.hist = d; this.histErr = ''; } }
      catch (e) { this.hist = null; this.histErr = '關係歷史讀取失敗(需要資料庫)。'; }
    },
    val(r, c) {
      if (r === c) return null;
      const hit = this.edgeMap[r + '|' + c]; if (!hit) return null;
      const [e, fwd] = hit;
      if (this.axis === 'conflict') return e.conflict_max;
      return fwd ? e[this.axis + '_ab'] : e[this.axis + '_ba'];
    },
    // a cell's small marks: this direction's romance stage, a falling-out, the week's trend
    mark(r, c) {
      const hit = this.edgeMap[r + '|' + c]; if (!hit || r === c) return '';
      const [e, fwd] = hit, st = (fwd ? e.stage_ab : e.stage_ba) || 'none';
      return (e.estranged ? '✕' : '') + (st === 'dating' || st === 'partners' ? '♥' : st === 'crushing' ? '♡' : '');
    },
    arrow(r, c) {
      const hit = this.edgeMap[r + '|' + c], i = ['friendship', 'trust', 'conflict'].indexOf(this.axis); if (!hit || r === c || i < 0) return '';
      const t = (hit[1] ? hit[0].trend_ab : hit[0].trend_ba) || [], d = t[i] || 0;
      return d >= 2 ? '▲' : d <= -2 ? '▼' : '';
    },
    fmtD: v => (v > 0 ? '+' : '−') + Math.abs(v).toFixed(1),
    sitOf: id => { const s = statusOf(id); return s === 'here' ? '' : SITUATION_ZH[s]; },
    selectPair(m) { this.pick(m.a || m.from, m.b || m.to); },
    cellStyle(r, c) { const v = this.val(r, c); return {background: cellColor(this.axis, v), color: v != null && v > 45 ? '#FFFDF7' : 'var(--ink-day)'}; },
    cellTitle(r, c) {
      const v = this.val(r, c), ax = MATRIX_AXES.find(x => x.key === this.axis).zh;
      if (r === c) return ''; if (v == null) return `${agentName(r)} 與 ${agentName(c)} 還沒有交集`;
      const [e, fwd] = this.edgeMap[r + '|' + c], st = STAGE_ZH[(fwd ? e.stage_ab : e.stage_ba) || 'none'];
      const t = (fwd ? e.trend_ab : e.trend_ba) || [0, 0, 0], i = ['friendship', 'trust', 'conflict'].indexOf(this.axis);
      const extra = (st ? ` · ${st}` : '') + (e.estranged ? ' · 鬧翻了' : '') + (i >= 0 && t[i] ? ` · 近一週 ${this.fmtD(t[i])}` : '');
      return (this.axis === 'conflict' ? `${agentName(r)} ↔ ${agentName(c)} 衝突(兩方向取高)${v}` : `${agentName(r)} 對 ${agentName(c)} 的${ax}:${v}`) + extra;
    },
    pick(r, c) { if (r !== c) { this.a = r; this.b = c; this.$nextTick(() => this.$refs.pairsec.scrollIntoView({behavior: 'smooth', block: 'start'})); } },
    carry(from, to, key) {
      const rows = ((this.hist && this.hist.history) || []).filter(h => h.a === from && h.b === to).sort((x, y) => x.day - y.day);
      const byDay = {}; rows.forEach(h => { byDay[h.day] = h[key]; });
      let v = rows.length ? rows[0][key] - rows[0]['d_' + key] : (key === 'conflict' ? 0 : 30);
      return this.days.map(d => { if (byDay[d] != null) v = byDay[d]; return v; });
    },
    swap() { const t = this.a; this.a = this.b; this.b = t; },
    jumpDay(day) { const bt = this.beatList.find(x => x.day === day); if (bt) this.jump(bt); },
    jump(bt) { nav.chronicle(bt.day, bt.minute); },
  },
  template: `
  <section class="relations view-scroll">
    <header class="view-head">
      <h1>關係</h1>
      <p class="muted">誰和誰在一起、誰喜歡誰、誰鬧翻了,以及這一週每段關係往哪裡走。結果都是規則定的,這裡只是照實列出。</p>
    </header>

    <h2 class="sec-title first">在一起、分開、鬧翻 <small>{{ settled.length }}</small></h2>
    <p v-if="graph && !settled.length" class="muted small">目前沒有人在交往,也沒有人分手或鬧翻。</p>
    <div class="bond-grid">
      <button v-for="(m, i) in settled" :key="'s' + i" class="bond" :class="[m.cls, {gone: m.gone}]" @click="selectPair(m)" title="看這兩人的關係曲線">
        <span class="faces"><Avatar :id="m.a" :size="26" framed/><Avatar :id="m.b" :size="26" framed/></span>
        <span class="bt"><b>{{ m.text }}</b>
          <small><Icon :name="m.icon" :size="12"/> {{ m.label }}<template v-if="m.since"> · 第 {{ m.since }} 天起</template>
            <template v-if="m.romance"> · 戀慕 {{ m.romance }}</template><template v-if="m.gone"> · 有一方已不在鎮上</template></small></span>
        <span v-if="Math.abs(m.trend) >= 0.5" class="tr" :class="m.trend > 0 ? 'up' : 'down'" title="近一週兩人友誼的平均變化">{{ m.trend > 0 ? '▲' : '▼' }} {{ fmtD(m.trend) }}</span>
      </button>
    </div>

    <h2 class="sec-title">還沒說出口的好感 <small>{{ crushes.length }}</small></h2>
    <p class="muted small">「互有好感」是兩邊都到了暗戀;「A → B」是只有 A 動了心。條件成熟後由規則擲骰決定誰去告白,告白的結果由對方自己的感受決定。</p>
    <div class="bond-grid">
      <button v-for="(m, i) in (allCrush ? crushes : crushes.slice(0, 6))" :key="'c' + i" class="bond" :class="[m.cls, {gone: m.gone}]" @click="selectPair(m)" title="看這兩人的關係曲線">
        <span class="faces"><Avatar :id="m.a" :size="26" framed/><Avatar :id="m.b" :size="26" framed/></span>
        <span class="bt"><b>{{ m.text }}</b>
          <small><Icon :name="m.icon" :size="12"/> {{ m.label }}<template v-if="m.since"> · 第 {{ m.since }} 天起</template>
            <template v-if="m.romance"> · 戀慕 {{ m.romance }}</template><template v-if="m.gone"> · 有一方已不在鎮上</template></small></span>
        <span v-if="Math.abs(m.trend) >= 0.5" class="tr" :class="m.trend > 0 ? 'up' : 'down'" title="近一週兩人友誼的平均變化">{{ m.trend > 0 ? '▲' : '▼' }} {{ fmtD(m.trend) }}</span>
      </button>
    </div>
    <button v-if="crushes.length > 6" class="link more" @click="allCrush = !allCrush">{{ allCrush ? '收起' : '顯示全部 ' + crushes.length + ' 段' }}</button>

    <h2 class="sec-title">這一週的走向</h2>
    <p class="muted small">友誼在近七天內動得最多的方向(A → B 是 A 對 B 的感受)。平常不相處的人,友誼會慢慢淡。</p>
    <div class="movers">
      <div><h3 class="up">▲ 變近</h3>
        <p v-if="!movers.up.length" class="muted small">沒有明顯變近的。</p>
        <button v-for="(m, i) in movers.up" :key="'u' + i" class="mover" @click="selectPair(m)"><Avatar :id="m.from" :size="18" framed/>{{ agentName(m.from) }} → <Avatar :id="m.to" :size="18" framed/>{{ agentName(m.to) }}
          <span class="tr up mono">{{ fmtD(m.d) }}</span><small class="muted">現在 {{ m.v }} · {{ m.bond }}</small></button></div>
      <div><h3 class="down">▼ 變遠</h3>
        <p v-if="!movers.down.length" class="muted small">沒有明顯變遠的。</p>
        <button v-for="(m, i) in movers.down" :key="'d' + i" class="mover" @click="selectPair(m)"><Avatar :id="m.from" :size="18" framed/>{{ agentName(m.from) }} → <Avatar :id="m.to" :size="18" framed/>{{ agentName(m.to) }}
          <span class="tr down mono">{{ fmtD(m.d) }}</span><small class="muted">現在 {{ m.v }} · {{ m.bond }}</small></button></div>
    </div>

    <h2 class="sec-title">全鎮矩陣</h2>
    <p class="muted small">每一格是「列」對「欄」的感受(有方向);衝突取兩方向較高者。♥ 交往或伴侶、♡ 暗戀、✕ 鬧翻;▲▼ 是近一週的明顯變化。點一格,下方看兩人的歷史曲線。</p>
    <div class="axis-switch" role="tablist">
      <div class="seg"><button v-for="ax in MATRIX_AXES" :key="ax.key" :class="{active: axis === ax.key}" @click="axis = ax.key">{{ ax.zh }}</button></div>
      <label v-if="goneCount" class="small muted gone-toggle"><input type="checkbox" v-model="showGone"> 也列出已搬離 / 已過世的 {{ goneCount }} 人</label>
    </div>
    <div class="matrix-wrap">
      <table class="matrix" v-if="graph">
        <thead><tr><th class="corner">從 ↓ 對 →</th><th v-for="c in CAST" :key="c" :title="agentName(c)" :class="{gone: !!sitOf(c)}"><Avatar :id="c" :size="16" framed/><span>{{ agentName(c) }}</span></th></tr></thead>
        <tbody>
          <tr v-for="r in CAST" :key="r">
            <th :class="{gone: !!sitOf(r)}" :title="sitOf(r)"><Avatar :id="r" :size="16" framed/><span>{{ agentName(r) }}</span></th>
            <td v-for="c in CAST" :key="c" :class="{diag: r === c, sel: r === a && c === b}" :style="cellStyle(r, c)" :title="cellTitle(r, c)" @click="pick(r, c)">
              {{ r === c ? '' : (val(r, c) ?? '·') }}<sup v-if="mark(r, c)" class="mk">{{ mark(r, c) }}</sup><sub v-if="arrow(r, c)" class="ar">{{ arrow(r, c) }}</sub>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="muted">讀取中…</p>
      <div class="legend-ramp"><span>0</span><i :style="{background: rampCss}"></i><span>100</span><span class="muted small">· 表示還沒有交集</span></div>
    </div>

    <h2 ref="pairsec" class="sec-title">兩人的關係歷史</h2>
    <div class="pair-pick">
      <select v-model="a"><option v-for="c in CAST" :key="c" :value="c">{{ agentName(c) }}</option></select>
      <button class="btn icon-only" @click="swap" title="交換" aria-label="交換"><Icon name="shuffle" :size="15"/></button>
      <select v-model="b"><option v-for="c in CAST" :key="c" :value="c">{{ agentName(c) }}</option></select>
    </div>
    <div class="legend">
      <span><i class="sw" :style="{background: 'var(--r-' + a + ')'}"></i>{{ agentName(a) }} → {{ agentName(b) }}</span>
      <span><i class="sw" :class="{dash: dashB}" :style="{background: 'var(--r-' + b + ')'}"></i>{{ agentName(b) }} → {{ agentName(a) }}</span>
      <span class="muted small">金色點 = 兩人的大事,點擊翻到鎮誌</span>
    </div>
    <div ref="curves" class="curves">
      <p v-if="a === b" class="muted">請選兩位不同的居民。</p>
      <p v-else-if="histErr" class="muted">{{ histErr }}</p>
      <template v-else-if="hist">
        <p v-if="!hist.history.length" class="muted">這兩人之間的關係還沒有變動過的紀錄。</p>
        <Curve v-for="ax in AXES" :key="ax.key" :axis="ax" :series="series[ax.key]" :days="days" :beats="hist.beats" :a="a" :b="b" :width="width" :dash-b="dashB" @beat="jumpDay"/>
      </template>
    </div>
    <div v-if="hist && beatList.length" class="pair-beats">
      <div class="lab">兩人的大事(點擊翻到鎮誌)</div>
      <button v-for="(bt, i) in beatList" :key="i" class="beat-chip" :class="bt.tier" @click="jump(bt)">
        <b>D{{ bt.day }}</b> {{ bt.s.what }} <span class="muted">{{ bt.s.who }}</span>
      </button>
    </div>
  </section>`,
};
