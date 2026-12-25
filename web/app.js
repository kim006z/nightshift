/* Nightshift — the case room.
 *
 * Reads data/runs.json (written by tools/make_web.py from the recorded runs)
 * and renders one trace at a time: model calls, tool calls with their real
 * results, guardrail decisions, approvals and the handover memo.
 */
(function () {
  'use strict';

  var state = { data: null, current: null, filter: 'all' };
  var $ = function (sel) { return document.querySelector(sel); };

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function badge(text, kind) { return el('span', 'badge ' + (kind || ''), text); }

  function fmtSeconds(value) { return (value || 0).toFixed(1) + 's'; }
  function fmtNumber(value) { return (value || 0).toLocaleString('en-US'); }

  function actionLabel(action) {
    return String(action || '').replace(/_/g, ' ');
  }

  function actionKind(action) {
    if (action === 'silence') return 'good';
    if (action === 'escalate') return 'warn';
    return 'good';
  }

  function load() {
    return fetch('data/runs.json').then(function (r) { return r.json(); }).then(function (data) {
      state.data = data;
      state.current = data.cases[0];
      renderScore();
      renderCases();
      renderCase();
      $('#build').textContent = data.cases.length + ' cases · ' + data.cases.reduce(function (a, c) {
        return a + c.trace.length;
      }, 0) + ' trace events · recorded ' + data.generated;
    }).catch(function (err) {
      document.querySelector('main').innerHTML = '<p class="lede">The run data did not load.</p><p class="sub">' +
        String(err) + ' — serve the folder: <code>python3 -m http.server</code></p>';
    });
  }

  function renderScore() {
    var cases = state.data.cases;
    var correct = cases.filter(function (c) { return (c.acceptable || [c.expected]).indexOf(c.action_class) >= 0; }).length;
    var tokens = cases.reduce(function (a, c) { return a + c.tokens; }, 0);
    var seconds = cases.reduce(function (a, c) { return a + c.elapsed_s; }, 0);
    var approvals = cases.reduce(function (a, c) { return a + c.approvals.length; }, 0);
    var strip = $('#score');
    strip.innerHTML = '';
    [[cases.length + ' incidents', 'replayed from real runs', ''],
     [correct + '/' + cases.length, 'action class correct', correct === cases.length ? 'good' : ''],
     [approvals, 'human approvals used', ''],
     [fmtNumber(Math.round(tokens / cases.length)) + ' tok', 'average per case', ''],
     [fmtSeconds(seconds / cases.length), 'average wall clock', '']].forEach(function (item) {
      var box = el('div');
      box.appendChild(el('div', 'k', item[1]));
      box.appendChild(el('div', 'v', item[0]));
      box.appendChild(el('div', 's', item[2] === 'good' ? 'scored against the expected class' : ''));
      strip.appendChild(box);
    });
  }

  function renderCases() {
    var list = $('#cases');
    list.innerHTML = '';
    state.data.cases.forEach(function (item) {
      var button = el('button', 'case');
      if (item === state.current) button.setAttribute('aria-current', 'true');
      button.appendChild(el('span', 'id', item.case_id));
      button.appendChild(el('span', 'title', item.title));
      var badges = el('div', 'badges');
      badges.appendChild(badge(actionLabel(item.action_class), actionKind(item.action_class)));
      badges.appendChild(badge(item.phase, item.phase === 'closed' || item.phase === 'silenced' ? 'good' : 'warn'));
      if (item.approvals.length) badges.appendChild(badge(item.approvals.length + ' approval', 'info'));
      badges.appendChild(badge(fmtSeconds(item.elapsed_s)));
      button.appendChild(badges);
      button.addEventListener('click', function () {
        state.current = item;
        renderCases();
        renderCase();
        keepCaseHeadInView();
      });
      list.appendChild(button);
    });
  }

  function keepCaseHeadInView() {
    var head = $('#case-head');
    if (head.getBoundingClientRect().top < 8) {
      window.scrollTo(0, Math.max(0, head.getBoundingClientRect().top + window.pageYOffset - 14));
    }
  }

  function renderCase() {
    var item = state.current;
    var head = $('#case-head');
    head.innerHTML = '';
    head.appendChild(el('h1', null, item.title));
    head.appendChild(el('div', 'hyp', item.hypothesis || 'Silenced before a hypothesis was needed.'));
    var meta = el('div', 'meta');
    [[item.case_id, ''], ['phase ' + item.phase, ''], ['took ' + actionLabel(item.action_class), ''],
     ['expected ' + (item.acceptable || [item.expected]).map(actionLabel).join(' / '), ''],
     [item.model_calls + ' model calls', ''], [item.tool_calls + ' tool calls', ''],
     [fmtNumber(item.tokens) + ' tokens', ''], [fmtSeconds(item.elapsed_s), ''],
     ['confidence ' + (item.confidence || 0).toFixed(2), '']].forEach(function (pair) {
      meta.appendChild(el('span', null, pair[0]));
    });
    head.appendChild(meta);
    if (item.approvals.length) {
      var approvalLine = el('div', 'memo-line',
        'Approved by ' + item.approvals.map(function (a) { return a.approver + ' (' + actionLabel(a.action) + ', ' + a.risk + ')'; }).join(', '));
      head.appendChild(approvalLine);
    }

    var timeline = $('#timeline');
    timeline.innerHTML = '';
    item.trace.forEach(function (event) { timeline.appendChild(renderEvent(event)); });
    applyFilter();

    var memo = $('#memo');
    memo.innerHTML = '';
    if (item.memo && item.memo.title) {
      memo.appendChild(el('h2', null, 'Handover'));
      memo.appendChild(el('h3', null, item.memo.title));
      memo.appendChild(el('p', null, item.memo.summary || ''));
      var kv = el('dl', 'kv');
      [['impact', item.memo.impact], ['resolution', item.memo.resolution]].forEach(function (pair) {
        kv.appendChild(el('dt', null, pair[0]));
        kv.appendChild(el('dd', null, pair[1] || '—'));
      });
      memo.appendChild(kv);
      if ((item.memo.timeline || []).length) {
        memo.appendChild(el('h2', null, 'Timeline'));
        var ul = el('ul');
        item.memo.timeline.forEach(function (line) { ul.appendChild(el('li', null, line)); });
        memo.appendChild(ul);
      }
      if ((item.memo.next_steps || []).length) {
        memo.appendChild(el('h2', null, 'Next'));
        var ul2 = el('ul');
        item.memo.next_steps.forEach(function (line) { ul2.appendChild(el('li', null, line)); });
        memo.appendChild(ul2);
      }
    }
  }

  function renderEvent(event) {
    var li = el('li', 'event ' + event.kind);
    var head = el('div', 'head');
    head.appendChild(el('span', 't', event.t.toFixed(2) + 's'));
    head.appendChild(el('span', 'kind', event.kind));
    if (event.agent) head.appendChild(el('span', 'who', event.agent));
    if (event.tool) head.appendChild(el('span', 'who', event.tool));
    li.appendChild(head);

    var summary = '';
    var payload = null;
    switch (event.kind) {
      case 'model':
        summary = event.model + ' · ' + (event.tokens_in || 0) + '+' + (event.tokens_out || 0) +
          ' tokens · ' + (event.latency_ms || 0) + ' ms' + (event.repaired ? ' · repaired' : '');
        break;
      case 'tool':
        summary = JSON.stringify(event.args || {}) + (event.ok ? '' : ' → ' + event.error);
        payload = event.data;
        break;
      case 'decision':
        summary = '"' + event.decision + '" — ' + event.reason;
        break;
      case 'hypothesis':
        var planSteps = (event.plan || []).map(function (s) { return actionLabel(s.action); });
        summary = 'confidence ' + (event.confidence || 0).toFixed(2) + ' · ' +
          (event.evidence || []).length + ' cited calls · plan: ' +
          (planSteps.length ? planSteps.join(', ') : 'none proposed');
        payload = event.plan;
        break;
      case 'guardrail':
        summary = (event.stage || '') + ': ' + (event.action || '') + ' — ' +
          (event.detail || (event.problems || []).join('; ') || event.notes || '');
        break;
      case 'finding_end':
        summary = event.why || '';
        break;
      case 'memo':
        summary = (event.title ? event.title + ' — ' : '') + (event.summary || '');
        break;
      case 'approval':
        summary = event.approver + ' approved ' + actionLabel(event.action) + ' on ' + event.target + ' (' + event.risk + ')';
        break;
      case 'escalation':
        summary = 'to ' + event.team + ': ' + event.reason;
        break;
      case 'degraded':
        summary = event.reason;
        break;
      case 'case_end':
        summary = 'finished in phase ' + event.phase + ' — ' + actionLabel(event.action_class);
        break;
      case 'case_start':
        summary = event.alert.title + ' · ' + event.alert.severity + ' · ' + event.alert.value +
          ' vs threshold ' + event.alert.threshold;
        break;
      default:
        summary = event.detail || event.reason || '';
    }
    if (summary) li.appendChild(el('div', 'summary', summary));

    if (payload !== null && payload !== undefined) {
      var pre = el('pre', null, JSON.stringify(payload, null, 1).slice(0, 2400));
      pre.hidden = true;
      li.appendChild(pre);
      var toggle = el('button', 'toggle', 'show result');
      toggle.addEventListener('click', function () {
        pre.hidden = !pre.hidden;
        toggle.textContent = pre.hidden ? 'show result' : 'hide result';
      });
      li.appendChild(toggle);
    }
    li.dataset.kind = event.kind;
    return li;
  }

  function applyFilter() {
    Array.prototype.forEach.call(document.querySelectorAll('#timeline .event'), function (node) {
      var kind = node.dataset.kind;
      var show = state.filter === 'all' ||
        (state.filter === 'model' && kind === 'model') ||
        (state.filter === 'tool' && kind === 'tool') ||
        (state.filter === 'guardrail' && (kind === 'guardrail' || kind === 'approval' || kind === 'decision'));
      node.hidden = !show;
    });
  }

  Array.prototype.forEach.call(document.querySelectorAll('#filters button'), function (button) {
    button.addEventListener('click', function () {
      state.filter = button.dataset.filter;
      Array.prototype.forEach.call(document.querySelectorAll('#filters button'), function (other) {
        other.classList.toggle('on', other === button);
      });
      applyFilter();
    });
  });

  load();
})();
