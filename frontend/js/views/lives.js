// 人生: who lives here and what each life has come to. Three pages:
//   這一生  one resident: where their life stands now (work, illness, mourning, family,
//           love), projects under way with progress, finished works (readable), skills,
//           and the timeline of what is settled about them (the fact ledger).
//   事實帳  the whole town's ledger, browsable by person and by kind.
//   作品    every work in town: what it is, who made it, where it stands now.
// The roster on the left tells in town / moved away / dead apart, and lists the town's
// newborns (family members, not residents). Everything here is state the rules settled;
// the only free text is a work's content and a resident's own words about themself.
import {store, nav, getJSON} from '../store.js';
import {PEOPLE, agentName, locName, occName, resolve, fmtDay, chapterTitle, presentIds, allIds,
  SITUATION_ZH, STAGE_ZH, FACT_KIND_ZH, FACT_GROUPS, SKILL_ZH, WORK_CAT_ZH, WORK_STATUS_ZH, SIZE_ZH,
  CAUSE_ZH, LEAVE_ZH} from '../names.js';
import {Avatar, Icon} from '../ui.js';

const LIVE = ['in_progress', 'finishing'];
const KIND_GROUP = {}; for (const [g, kinds] of FACT_GROUPS) for (const k of kinds) KIND_GROUP[k] = g;
const KIND_ICON = {relationship: 'heart', cohabit: 'home', transition: 'shuffle', chapter_closed: 'bookopen',
  work_completed: 'hammer', work_failed: 'flag', work_sold: 'coins', work_gifted: 'heart', shop_menu: 'shop',
  skill_learned: 'up', wish_completed: 'flag', wish_failed: 'flag', wish_abandoned: 'flag',
  moved_in: 'door', moved_out: 'door', illness: 'pulse', death: 'candle', new_life: 'baby',
  shop_opened: 'shop', shop_closed: 'shop', shop_taken: 'shop'};
const GENDER_ZH = {male: '男', female: '女'};
const pct = w => Math.round(Math.min(1, (w.hours_done || 0) / Math.max(0.1, w.hours_needed || 1)) * 100);

// One fact row (used by the personal timeline and the town ledger).
const FactRow = {
  components: {Avatar, Icon},
  props: {f: Object, who: Boolean},
  methods: {
    resolve, agentName, kind: k => FACT_KIND_ZH[k] || k, icon: k => KIND_ICON[k] || 'dot',
    open() { nav.chronicle(this.f.day, this.f.minute); },
    life(id) { nav.life(id); },
  },
  template: `
  <li class="fact" :class="f.kind" :style="{'--rc': 'var(--r-' + f.subject + ')'}">
    <button class="day mono" @click="open" title="翻到鎮誌的這一天">第 {{ f.day }} 天</button>
    <Icon :name="icon(f.kind)" :size="15"/>
    <span class="kind">{{ kind(f.kind) }}</span>
    <button v-if="who" class="subj link" @click="life(f.subject)"><Avatar :id="f.subject" :size="16"/>{{ agentName(f.subject) }}</button>
    <span class="txt">{{ resolve(f.text) }}</span>
  </li>`,
};

// One work, as a card. Its content is what the maker wrote (or, for writing, the text itself).
const WorkCard = {
  components: {Avatar, Icon},
  props: {w: Object, open: Boolean},
  emits: ['toggle'],
  computed: {
    live() { return LIVE.includes(this.w.status); },
    pct() { return pct(this.w); },
    where() {
      const w = this.w;
      if (w.status === 'sold' || w.status === 'gifted') return `在 ${agentName(w.holder)} 手上`;
      if ((w.effects || []).includes('menu')) return `${locName(w.location)} 的菜單上`;
      if ((w.effects || []).includes('landmark')) return `${locName(w.location)} 的地標`;
      if ((w.effects || []).includes('placed')) return `擺在 ${locName(w.location)}`;
      return locName(w.location);
    },
  },
  methods: {
    agentName, resolve, cat: c => WORK_CAT_ZH[c] || '作品', st: s => WORK_STATUS_ZH[s] || s, size: s => SIZE_ZH[s] || s,
    use(u) { return `第 ${u.day} 天${u.what === 'sold' ? '賣給' : '送給'} ${agentName(u.to)}` + (u.price ? `($${Math.round(u.price)})` : ''); },
    life(id) { nav.life(id); },
  },
  template: `
  <article class="work" :class="[w.status, {open}]">
    <header @click="$emit('toggle')">
      <b>{{ w.name }}</b>
      <span class="badge" :class="{active: live, completed: w.status === 'completed'}">{{ st(w.status) }}</span>
      <span class="muted small">{{ cat(w.category) }} · {{ size(w.size) }}</span>
    </header>
    <p class="small muted by">
      <button v-for="a in w.authors" :key="a" class="link" @click="life(a)"><Avatar :id="a" :size="15"/>{{ agentName(a) }}</button>
      <span>· {{ where }}</span>
      <span v-if="w.completed_day">· 第 {{ w.started_day }}–{{ w.completed_day }} 天</span><span v-else>· 第 {{ w.started_day }} 天動工</span>
    </p>
    <div v-if="live" class="req total"><span class="small">進度</span><span class="bar gold"><i :style="{width: pct + '%'}"></i></span>
      <span class="n mono small">{{ pct }}%({{ (w.hours_done || 0).toFixed(1) }}/{{ (w.hours_needed || 0).toFixed(1) }} 小時)</span></div>
    <p v-if="w.content" class="content" :class="{clamp: !open}" @click="$emit('toggle')">{{ resolve(w.content) }}</p>
    <p v-else-if="w.status === 'finishing'" class="small muted">做完了,正在寫下它是什麼。</p>
    <p v-if="open && (w.uses || []).length" class="small muted">{{ w.uses.map(use).join(';') }}</p>
  </article>`,
};

export default {
  components: {Avatar, Icon, FactRow, WorkCard},
  data: () => ({tab: 'life', a: null, err: '', facts: [], works: [], fWho: '', fGroup: '', lGroup: '', wStatus: '', openWork: null}),
  setup: () => ({FACT_GROUPS}),
  computed: {
    store: () => store,
    PEOPLE_BY: () => PEOPLE.by,
    id() { return store.lifeId && PEOPLE.by[store.lifeId] ? store.lifeId : (presentIds()[0] || allIds()[0]); },
    here() { return this.roster('here'); },
    away() { return this.roster('away'); },
    dead() { return this.roster('dead'); },
    family() { return PEOPLE.family; },
    everyone() { return allIds(); },
    p() { return PEOPLE.by[this.id] || {}; },
    // ---- this life
    statusLine() {
      const a = this.a; if (!a) return '';
      if (a.status === 'dead') { const f = (a.facts || []).filter(x => x.kind === 'death').pop(); return `${f ? '第 ' + f.day + ' 天' : ''}過世(${CAUSE_ZH[a.death_cause] || a.death_cause})`; }
      if (a.status === 'away') return `第 ${a.away_since} 天搬離小鎮`;
      return `住在 ${locName(a.home)}` + (a.arrived_day ? ` · 第 ${a.arrived_day} 天搬來` : '');
    },
    situation() {   // where this life stands right now, one plain sentence each
      const a = this.a, out = []; if (!a) return out;
      const today = store.todayDay;
      if (a.status === 'away') {
        const f = (a.facts || []).filter(x => x.kind === 'moved_out').pop();
        const why = f && f.meta && (f.meta.reasons || []).map(r => LEAVE_ZH[r]).filter(Boolean).join('、');
        out.push({icon: 'door', text: `已經不住在鎮上${why ? '(' + why + ')' : ''};一切都還留著,也許有一天會回來。`}); return out;
      }
      if (a.status === 'dead') { out.push({icon: 'candle', text: '已經離世。留下的作品和東西還在鎮上。'}); return out; }
      if ((a.situation || []).includes('child')) out.push({icon: 'baby', text: `孩子,由 ${a.guardians.map(g => agentName(g)).join(' 和 ')} 照顧;不工作、不管錢。`});
      else if (a.jobless_since) out.push({icon: 'coins', text: `待業中,自第 ${a.jobless_since} 天起(已 ${Math.max(0, today - a.jobless_since)} 天)。`, warn: true});
      else if (a.employer) out.push({icon: 'coins', text: `在 ${agentName(a.employer)} 的店裡工作(${occName(a.occupation)})。`});
      else out.push({icon: 'coins', text: `${occName(a.occupation)}。`});
      const shop = store.locations.find(l => l.owner === a.id); if (shop) out.push({icon: 'shop', text: `經營 ${locName(shop.id)}。`});
      if (a.ill) out.push({icon: 'pulse', warn: true, text: `${a.ill.serious ? '重病' : '生病'}中,自第 ${a.ill.since} 天起,在家休養` + (a.ill.seen ? ';醫生看過了。' : ';還沒有醫生看過。')});
      if (a.mourning) out.push({icon: 'candle', warn: true, text: `為 ${agentName(a.mourning.for)} 服喪,到第 ${a.mourning.until} 天。`});
      for (const r of a.relationships || []) {
        if (r.romance_stage === 'dating' || r.romance_stage === 'partners') out.push({icon: 'heart', text: `和 ${agentName(r.id)} ${r.romance_stage === 'partners' ? '是伴侶' : '交往中'}` + (r.status !== 'here' ? '(對方已不在鎮上)' : '') + '。'});
        else if (r.romance_stage === 'crushing') out.push({icon: 'heart', text: `心裡喜歡 ${agentName(r.id)}(戀慕 ${r.romance})。`});
        if (r.estranged) out.push({icon: 'split', warn: true, text: `和 ${agentName(r.id)} 鬧翻了,互不往來。`});
      }
      for (const f of a.family || []) out.push({icon: 'baby', text: `孩子 ${f.name} 第 ${f.born_day} 天出生。`});
      for (const c of a.children || []) out.push({icon: 'baby', text: `領養了 ${agentName(c)}。`});
      if (a.chapter && a.chapter.type !== 'ordinary') out.push({icon: 'bookmark', text: `人生章節:${chapterTitle(a.chapter.title)}(自第 ${a.chapter.started_on} 天)。`});
      return out;
    },
    projects() { return ((this.a && this.a.works) || []).filter(w => LIVE.includes(w.status)); },
    finished() { return ((this.a && this.a.works) || []).filter(w => !LIVE.includes(w.status)).sort((x, y) => (y.completed_day || y.started_day) - (x.completed_day || x.started_day)); },
    timeline() {
      const fs = ((this.a && this.a.facts) || []).slice().sort((x, y) => y.minute - x.minute);
      return this.lGroup ? fs.filter(f => KIND_GROUP[f.kind] === this.lGroup) : fs;
    },
    transitions() { return ((this.a && this.a.facts) || []).filter(f => f.kind === 'transition' || f.kind === 'chapter_closed').sort((x, y) => x.minute - y.minute); },
    // ---- the town's ledger
    ledger() {
      return this.facts.filter(f => (!this.fWho || f.subject === this.fWho) && (!this.fGroup || KIND_GROUP[f.kind] === this.fGroup))
        .sort((x, y) => y.minute - x.minute);
    },
    ledgerCount() { const c = {}; for (const f of this.facts) { const g = KIND_GROUP[f.kind] || '其他'; c[g] = (c[g] || 0) + 1; } return c; },
    workList() { return this.works.filter(w => !this.wStatus || (this.wStatus === 'live' ? LIVE.includes(w.status) : w.status === this.wStatus))
      .sort((x, y) => (y.completed_day || y.started_day) - (x.completed_day || x.started_day)); },
  },
  watch: {
    id: {handler() { this.a = null; this.load(); }, immediate: true},
    tab() { this.loadTown(); },
    'store.workId'(v) { if (v) { this.tab = 'works'; this.openWork = v; this.loadTown(); } },
  },
  created() {
    if (store.workId) { this.tab = 'works'; this.openWork = store.workId; }
    this.loadTown();
    this.timer = setInterval(() => { this.load(); this.loadTown(); }, 8000);
  },
  beforeUnmount() { clearInterval(this.timer); },
  methods: {
    agentName, occName, resolve, fmtDay, locName,
    sit: s => SITUATION_ZH[s] || s, stage: s => STAGE_ZH[s] || '', skill: k => SKILL_ZH[k] || k, gender: g => GENDER_ZH[g] || '',
    roster(status) { return allIds().filter(id => (PEOPLE.by[id] || {status: 'here'}).status === status); },
    pick(id) { store.lifeId = id; this.tab = 'life'; },
    inspect(id) { nav.inspect(id); },
    async load() {
      const id = this.id; if (!id) return;
      try { const d = await getJSON('/api/agents/' + id); if (id === this.id) { this.a = d; this.err = ''; } }
      catch (e) { if (id === this.id) this.err = '讀取失敗:' + e.message; }
    },
    async loadTown() {
      try {
        if (this.tab === 'ledger') this.facts = (await getJSON('/api/facts')).facts || [];
        if (this.tab === 'works') { this.works = (await getJSON('/api/works')).works || [];
          if (this.openWork) this.$nextTick(() => { const el = this.$el.querySelector('.work.open'); if (el) el.scrollIntoView({block: 'center'}); }); }
      } catch (e) { /* an old server without these endpoints: the lists stay empty */ }
    },
    toggle(id) { this.openWork = this.openWork === id ? null : id; store.workId = null; },
    leftLine(id) { const p = PEOPLE.by[id]; return p.status === 'dead' ? `${CAUSE_ZH[p.death_cause] || ''}過世` : `第 ${p.away_since} 天搬離`; },
  },
  template: `
  <section class="lives">
    <aside class="roster">
      <h2>在鎮上 <small>{{ here.length }} 人</small></h2>
      <button v-for="pid in here" :key="pid" class="rrow" :class="{sel: pid === id && tab === 'life'}" @click="pick(pid)" :style="{'--rc': 'var(--r-' + pid + ')'}">
        <Avatar :id="pid" :size="30" framed/>
        <span class="nm"><b>{{ agentName(pid) }}</b><small>{{ (PEOPLE_BY[pid] || {}).age }} 歲 · {{ occName((PEOPLE_BY[pid] || {}).occupation) }}</small></span>
        <span class="chips"><i v-for="s in ((PEOPLE_BY[pid] || {}).situation || [])" :key="s" class="chip" :class="s">{{ sit(s) }}</i></span>
      </button>
      <template v-if="family.length">
        <h2>鎮上的新生兒 <small>{{ family.length }}</small></h2>
        <div v-for="f in family" :key="f.name + f.born_day" class="rrow static">
          <span class="babe"><Icon name="baby" :size="18"/></span>
          <span class="nm"><b>{{ f.name }}</b><small>第 {{ f.born_day }} 天出生 · {{ (f.parents || []).map(x => agentName(x)).join(' 和 ') }} 的孩子</small></span>
        </div>
      </template>
      <template v-if="away.length">
        <h2>已搬離 <small>{{ away.length }} 人</small></h2>
        <button v-for="pid in away" :key="pid" class="rrow gone" :class="{sel: pid === id && tab === 'life'}" @click="pick(pid)">
          <Avatar :id="pid" :size="30" framed/><span class="nm"><b>{{ agentName(pid) }}</b><small>{{ leftLine(pid) }}</small></span>
        </button>
      </template>
      <template v-if="dead.length">
        <h2>已過世 <small>{{ dead.length }} 人</small></h2>
        <button v-for="pid in dead" :key="pid" class="rrow gone dead" :class="{sel: pid === id && tab === 'life'}" @click="pick(pid)">
          <Avatar :id="pid" :size="30" framed/><span class="nm"><b>{{ agentName(pid) }}</b><small>{{ leftLine(pid) }}</small></span>
        </button>
      </template>
    </aside>

    <div class="life view-scroll">
      <nav class="seg lifetabs" role="tablist">
        <button :class="{active: tab === 'life'}" @click="tab = 'life'"><Icon name="person" :size="14"/>這一生</button>
        <button :class="{active: tab === 'ledger'}" @click="tab = 'ledger'"><Icon name="ledger" :size="14"/>事實帳</button>
        <button :class="{active: tab === 'works'}" @click="tab = 'works'"><Icon name="hammer" :size="14"/>作品</button>
      </nav>

      <template v-if="tab === 'life'">
        <p v-if="err" class="muted">{{ err }}</p>
        <div v-else-if="!a" class="skel pad"><i></i><i></i><i></i></div>
        <template v-else>
          <header class="lhead" :class="a.status" :style="{'--rc': 'var(--r-' + a.id + ')'}">
            <Avatar :id="a.id" :size="72" framed/>
            <div>
              <h1>{{ agentName(a.id, a.name) }}</h1>
              <p class="muted">{{ gender(a.gender) }} · {{ a.age }} 歲 · {{ occName(a.occupation) }} · {{ statusLine }}</p>
              <p class="chips"><i v-for="s in a.situation" :key="s" class="chip" :class="s">{{ sit(s) }}</i>
                <button class="link" @click="inspect(a.id)">開角色卡(願望、記憶、決策)→</button></p>
              <p v-if="a.self_description" class="selfdesc">「{{ resolve(a.self_description) }}」</p>
            </div>
          </header>

          <h2 class="sec-title">此刻的處境</h2>
          <ul class="situ-list">
            <li v-for="(s, i) in situation" :key="i" :class="{warn: s.warn}"><Icon :name="s.icon" :size="15"/>{{ s.text }}</li>
          </ul>

          <h2 class="sec-title">進行中的專案 <small>{{ projects.length }}</small></h2>
          <p v-if="!projects.length" class="muted small">手上沒有正在做的東西。</p>
          <WorkCard v-for="w in projects" :key="w.id" :w="w" :open="openWork === w.id" @toggle="toggle(w.id)"/>

          <h2 class="sec-title">完成的作品 <small>{{ finished.length }}</small></h2>
          <p v-if="!finished.length" class="muted small">還沒有做完過什麼。</p>
          <div class="work-grid"><WorkCard v-for="w in finished" :key="w.id" :w="w" :open="openWork === w.id" @toggle="toggle(w.id)"/></div>

          <h2 class="sec-title">本事</h2>
          <p v-if="!a.skills.length" class="muted small">還沒有練出什麼本事。</p>
          <div v-for="s in a.skills" :key="s.skill" class="skillrow">
            <span>{{ skill(s.skill) }}</span>
            <span class="pips"><i v-for="n in 5" :key="n" :class="{on: n <= s.level}"></i></span>
            <span class="mono small muted">第 {{ s.level }} 級 · 累積 {{ s.points }}</span>
            <span v-if="a.learning.includes(s.skill)" class="chip new">正在學</span>
          </div>
          <p v-if="a.learning.filter(k => !a.skills.some(s => s.skill === k)).length" class="small muted">
            想學:{{ a.learning.filter(k => !a.skills.some(s => s.skill === k)).map(skill).join('、') }}</p>

          <h2 class="sec-title">人生的轉折</h2>
          <p v-if="!transitions.length" class="muted small">還沒有大的轉折。</p>
          <ol class="turns"><li v-for="f in transitions" :key="f.id"><b class="mono">第 {{ f.day }} 天</b><span>{{ resolve(f.text) }}</span></li></ol>

          <h2 class="sec-title">已成定局的事 <small>{{ (a.facts || []).length }}</small></h2>
          <div class="chipbar">
            <button class="chip" :class="{on: !lGroup}" @click="lGroup = ''">全部</button>
            <button v-for="g in FACT_GROUPS" :key="g[0]" class="chip" :class="{on: lGroup === g[0]}" @click="lGroup = g[0]">{{ g[0] }}</button>
          </div>
          <p v-if="!timeline.length" class="muted small">這一類還沒有紀錄。</p>
          <ul class="facts"><FactRow v-for="f in timeline" :key="f.id" :f="f"/></ul>
        </template>
      </template>

      <template v-if="tab === 'ledger'">
        <header class="view-head"><h1>事實帳</h1>
          <p class="muted">已經發生、不會再重來的事:由規則記下,不由誰的記憶決定。點日期翻到鎮誌的那一天。</p></header>
        <div class="chipbar">
          <select v-model="fWho"><option value="">所有人</option><option v-for="pid in everyone" :key="pid" :value="pid">{{ agentName(pid) }}</option></select>
          <button class="chip" :class="{on: !fGroup}" @click="fGroup = ''">全部 {{ facts.length }}</button>
          <button v-for="g in FACT_GROUPS" :key="g[0]" class="chip" :class="{on: fGroup === g[0]}" @click="fGroup = g[0]">{{ g[0] }} {{ ledgerCount[g[0]] || 0 }}</button>
        </div>
        <p v-if="!ledger.length" class="muted">沒有符合的紀錄。</p>
        <ul class="facts"><FactRow v-for="f in ledger" :key="f.id" :f="f" who/></ul>
      </template>

      <template v-if="tab === 'works'">
        <header class="view-head"><h1>作品</h1>
          <p class="muted">鎮上的人做出來的東西。點一件讀它的內容;擺在鎮上的,在「小鎮」地圖上也看得到。</p></header>
        <div class="chipbar">
          <button class="chip" :class="{on: !wStatus}" @click="wStatus = ''">全部 {{ works.length }}</button>
          <button v-for="s in [['live', '製作中'], ['completed', '已完成'], ['sold', '已賣出'], ['gifted', '已送出'], ['failed', '沒做成']]" :key="s[0]"
            class="chip" :class="{on: wStatus === s[0]}" @click="wStatus = s[0]">{{ s[1] }}</button>
        </div>
        <p v-if="!workList.length" class="muted">還沒有作品。</p>
        <div class="work-grid"><WorkCard v-for="w in workList" :key="w.id" :w="w" :open="openWork === w.id" @toggle="toggle(w.id)"/></div>
      </template>
    </div>
  </section>`,
};
