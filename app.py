"""Wordle Solver — a polished Dash web app that recommends your next guess and
ranks the most likely answers by how common each word is in English.

Word likelihoods come from the self-contained `wordfreq` package (no runtime
downloads), so the app works fully offline and never blocks on a network call.
"""

import dash
from dash import dcc, html, ctx, ALL
from dash.dependencies import Input, Output, State
from dash.exceptions import PreventUpdate
import dash_bootstrap_components as dbc
from collections import Counter

# --- Word list -------------------------------------------------------------
try:
    with open('wordle_words.txt', 'r') as f:
        ALL_WORDS = sorted({
            w.strip().lower() for w in f
            if len(w.strip()) == 5 and w.strip().isalpha()
        })
except FileNotFoundError:
    ALL_WORDS = ["apple", "braid", "rates", "hasty", "nasty", "robot", "crane"]

# --- Likelihood weights ----------------------------------------------------
# A word's chance of being the answer is proxied by how common it is in English.
# zipf_frequency is a log10 scale; 10**(zipf*0.5) softens the huge dynamic range
# into believable, visually informative percentages while keeping the ranking.
try:
    from wordfreq import zipf_frequency
    WEIGHT = {w: 10 ** (zipf_frequency(w, 'en') * 0.5) for w in ALL_WORDS}
except Exception:  # pragma: no cover - graceful fallback if wordfreq is absent
    WEIGHT = {w: 1.0 for w in ALL_WORDS}

# Wordle feedback <-> internal state mapping
RESULT_OF = {'absent': 'B', 'present': 'Y', 'correct': 'G'}
STATE_OF = {'B': 'absent', 'Y': 'present', 'G': 'correct'}
NEXT_STATE = {'absent': 'present', 'present': 'correct', 'correct': 'absent'}

DARK_THEME = dbc.themes.DARKLY
LIGHT_THEME = dbc.themes.FLATLY


# --- Core solving logic ----------------------------------------------------

def filter_word_list(word_list, guesses):
    """Return the words consistent with every (guess, result) clue so far.

    Handles duplicate letters correctly: a letter is only 'absent' if it isn't
    simultaneously green/yellow in the same guess, and each clued letter must
    appear at least as many times as it was marked green or yellow.
    """
    greens, yellows, blacks = {}, {}, set()

    for guess, result in guesses:
        temp_greens = {i: ch for i, (ch, st) in enumerate(zip(guess, result)) if st == 'G'}
        for i, (ch, st) in enumerate(zip(guess, result)):
            if st == 'G':
                greens[i] = ch
            elif st == 'Y':
                yellows.setdefault(ch, []).append(i)
            elif st == 'B' and ch not in temp_greens.values():
                blacks.add(ch)

    # A letter proven green/yellow somewhere can't be globally black.
    blacks -= set(greens.values()) | set(yellows.keys())
    for ch in greens.values():
        yellows.pop(ch, None)

    out = []
    for word in word_list:
        if any(word[p] != ch for p, ch in greens.items()):
            continue
        if any(ch not in word or any(word[p] == ch for p in pos)
               for ch, pos in yellows.items()):
            continue
        if any(ch in word for ch in blacks):
            continue
        clued = list(greens.values()) + list(yellows.keys())
        if any(word.count(ch) < clued.count(ch) for ch in set(clued)):
            continue
        out.append(word)
    return out


def analyze(candidates, opening=False):
    """Score the remaining candidates.

    Returns (best_guess, ranked_by_likelihood, likelihood_dict).
    - likelihood: P(word is the answer), proportional to English commonness.
    - best_guess: once any clue narrows the field, this is simply the most
      likely answer (so the headline matches the #1 word in the ranked list).
      For the opening move there are no clues yet, so we instead pick a strong,
      high-information starter built from the most common letters.
    """
    weights = {w: WEIGHT.get(w, 1.0) for w in candidates}
    total = sum(weights.values()) or 1.0
    likelihood = {w: weights[w] / total for w in candidates}

    letter_counts = Counter()
    pos_counts = [Counter() for _ in range(5)]
    for w in candidates:
        for i, ch in enumerate(w):
            letter_counts[ch] += 1
            pos_counts[i][ch] += 1

    info = {}
    for w in candidates:
        seen, score = set(), 0
        for i, ch in enumerate(w):
            if ch in seen:
                continue
            seen.add(ch)
            score += letter_counts[ch] + pos_counts[i][ch]
        info[w] = score

    ranked = sorted(candidates, key=lambda w: (likelihood[w], info[w]), reverse=True)

    if opening:
        # No clues yet: maximise letter information, nudging toward a real word.
        max_info = max(info.values()) or 1
        max_like = max(likelihood.values()) or 1
        best = max(candidates, key=lambda w: 0.85 * info[w] / max_info
                   + 0.15 * likelihood[w] / max_like)
    else:
        best = ranked[0]  # the most likely remaining answer

    return best, ranked, likelihood


# --- View helpers ----------------------------------------------------------

def hero_tiles(word, kind='rec'):
    """Five large tiles spelling out a word (used for the recommendation)."""
    word = (word or '').upper()
    return html.Div(
        [html.Div(word[i] if i < len(word) else '', className=f'wtile wtile--{kind}')
         for i in range(5)],
        className='wtiles',
    )


def likely_rows(ranked, likelihood, limit=8):
    """Ranked list of the most probable answers with relative likelihood bars."""
    if not ranked:
        return html.Div('No candidates to rank.', className='hist-empty')
    top = likelihood[ranked[0]] or 1
    rows = []
    for idx, w in enumerate(ranked[:limit]):
        pct = likelihood[w] * 100
        rows.append(html.Div([
            html.Div(str(idx + 1), className='lk-rank'),
            html.Div(w.upper(), className='lk-word'),
            html.Div(html.Div(className='lk-bar-fill',
                              style={'width': f'{max(6, 100 * likelihood[w] / top):.0f}%'}),
                     className='lk-bar'),
            html.Div(f'{pct:.1f}%', className='lk-pct'),
        ], className='lk-row' + (' lk-row--top' if idx == 0 else '')))
    return rows


def history_rows(guesses):
    """Chronological-from-newest list of past guesses as mini coloured tiles."""
    if not guesses:
        return html.Div('No guesses yet — submit your first one to begin.',
                        className='hist-empty')
    rows = []
    for n, (guess, result) in enumerate(guesses, start=1):
        tiles = [html.Div(guess[i].upper(),
                          className=f'wtile wtile--sm wtile--{STATE_OF[result[i]]}')
                 for i in range(5)]
        rows.append(html.Div([
            html.Div(str(n), className='hist-num'),
            html.Div(tiles, className='wtiles wtiles--sm'),
        ], className='hist-row'))
    return list(reversed(rows))


def stat_pill(text, color):
    return dbc.Badge(text, color=color, className='stat-pill', pill=True)


def build_outputs(game_state):
    """Compute every dynamic view (hero, likely list, history, stat) from state."""
    guesses = game_state['guesses']
    candidates = game_state['word_list']
    solved = game_state.get('solved')
    history = history_rows(guesses)
    n = len(candidates)

    if solved:
        return (hero_tiles(solved, 'correct'),
                f"Solved in {len(guesses)} guess{'es' if len(guesses) != 1 else ''}!  🎉",
                'rec-card rec-card--win',
                html.Div('Nice work! Hit Reset to solve another.', className='hist-empty'),
                history,
                stat_pill('Solved', 'success'))

    if n == 0:
        return (hero_tiles('', 'empty'),
                "No words match these clues — double-check the tile colours.",
                'rec-card rec-card--err',
                html.Div('Nothing to rank.', className='hist-empty'),
                history,
                stat_pill('0 possible words', 'danger'))

    opening = not guesses
    best, ranked, likelihood = analyze(candidates, opening=opening)
    if opening:
        meta = "A strong opening guess — it reveals the most common letters."
    elif n == 1:
        meta = "Only one possibility remains — this has to be the answer."
    else:
        meta = (f"{n:,} possible words left · "
                f"{likelihood[best] * 100:.0f}% chance this is the answer")
    return (hero_tiles(best, 'rec'),
            meta,
            'rec-card',
            likely_rows(ranked, likelihood),
            history,
            stat_pill(f"{n:,} possible word{'s' if n != 1 else ''}", 'primary'))


def initial_state():
    return {'word_list': list(ALL_WORDS), 'guesses': [], 'solved': None}


# --- App + layout ----------------------------------------------------------

app = dash.Dash(__name__, title='Wordle Solver')
server = app.server

INIT = build_outputs(initial_state())

app.index_string = '''
<!DOCTYPE html>
<html>
<head>
    {%metas%}
    <title>{%title%}</title>
    {%favicon%}
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@600;700;800&display=swap" rel="stylesheet">
    <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/bootstrap-icons.css">
    {%css%}
    <style>
        :root{
            --wg:#6aaa64; --wy:#c9b458; --wa:#787c7e;
            --accent:#6366f1; --accent2:#8b5cf6;
        }
        body{ font-family:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; }
        .app-bg{
            min-height:100vh;
            background:
              radial-gradient(1100px 560px at 8% -8%, rgba(99,102,241,.13), transparent 60%),
              radial-gradient(1000px 520px at 108% 4%, rgba(139,92,246,.13), transparent 55%);
        }
        .mono{ font-family:'JetBrains Mono',ui-monospace,monospace; }

        /* Header */
        .brand{
            width:46px;height:46px;border-radius:13px;
            display:flex;align-items:center;justify-content:center;
            background:linear-gradient(135deg,var(--accent),var(--accent2));
            color:#fff;font-weight:800;font-size:1.5rem;
            box-shadow:0 8px 20px rgba(99,102,241,.35);
        }
        .icon-btn{
            width:44px;height:44px;border-radius:12px;border:1px solid var(--bs-border-color);
            background:var(--bs-body-bg);color:var(--bs-body-color);
            display:flex;align-items:center;justify-content:center;font-size:1.15rem;
            transition:transform .12s ease, box-shadow .2s;
        }
        .icon-btn:hover{ transform:translateY(-2px); box-shadow:0 8px 18px rgba(2,6,23,.12); color:var(--accent); }

        /* Cards */
        .app-card{
            border:1px solid var(--bs-border-color)!important;
            border-radius:18px!important;
            box-shadow:0 14px 34px rgba(2,6,23,.07), 0 2px 6px rgba(2,6,23,.04);
        }
        .sec-label{
            font-size:.7rem;font-weight:800;letter-spacing:.15em;text-transform:uppercase;
            color:var(--bs-secondary-color);
        }

        /* Recommendation hero */
        .rec-card{
            border-radius:22px!important;
            border:1px solid rgba(99,102,241,.22)!important;
            background:linear-gradient(135deg, rgba(99,102,241,.12), rgba(139,92,246,.07));
            box-shadow:0 18px 44px rgba(99,102,241,.14);
        }
        .rec-card--win{
            background:linear-gradient(135deg, rgba(106,170,100,.18), rgba(106,170,100,.06));
            border-color:rgba(106,170,100,.45)!important;
        }
        .rec-card--err{
            background:linear-gradient(135deg, rgba(220,53,69,.13), rgba(220,53,69,.05));
            border-color:rgba(220,53,69,.4)!important;
        }

        /* Tiles */
        .wtiles{ display:flex; gap:.55rem; justify-content:center; flex-wrap:wrap; }
        .wtiles--sm{ gap:.3rem; justify-content:flex-start; }
        .wtile{
            width:60px;height:60px;border-radius:13px;
            display:flex;align-items:center;justify-content:center;
            font-weight:800;font-size:2rem;line-height:1;text-transform:uppercase;
            border:2px solid transparent;color:#fff;
            transition:transform .12s ease, background .2s, border-color .2s;
        }
        .wtile--empty{ border-color:var(--bs-border-color); background:transparent; color:var(--bs-secondary-color); }
        .wtile--absent{ background:var(--wa); border-color:var(--wa); }
        .wtile--present{ background:var(--wy); border-color:var(--wy); }
        .wtile--correct{ background:var(--wg); border-color:var(--wg); }
        .wtile--rec{
            background:linear-gradient(135deg,var(--accent),var(--accent2));
            box-shadow:0 10px 22px rgba(99,102,241,.4);
            animation:pop .26s ease;
        }
        .wtile--in{ cursor:pointer; }
        .wtile--in:hover{ transform:translateY(-3px); }
        .wtile--in:active{ transform:scale(.92); }
        .wtile--sm{ width:34px;height:34px;border-radius:8px;font-size:1.05rem; }
        @keyframes pop{ 0%{ transform:scale(.82); opacity:.4; } 100%{ transform:scale(1); opacity:1; } }

        /* Guess input */
        .guess-input{
            text-align:center;text-transform:uppercase;letter-spacing:.45em;
            font-weight:700;font-size:1.6rem;border-radius:14px;height:auto;padding:.7rem 0 .7rem .45em;
            font-family:'JetBrains Mono',monospace;border:2px solid var(--bs-border-color);
        }
        .guess-input:focus{ border-color:var(--accent); box-shadow:0 0 0 .25rem rgba(99,102,241,.22); }

        /* Buttons */
        .btn-accent{
            background:linear-gradient(135deg,var(--accent),var(--accent2));
            border:none;color:#fff;font-weight:700;border-radius:13px;
            box-shadow:0 8px 20px rgba(99,102,241,.32);
        }
        .btn-accent:hover{ filter:brightness(1.06); color:#fff; }
        .btn-accent:disabled{ opacity:.45; box-shadow:none; }

        /* Likely answers */
        .lk-row{ display:flex; align-items:center; gap:.65rem; padding:.45rem .55rem; border-radius:11px; }
        .lk-row--top{ background:rgba(106,170,100,.12); }
        .lk-rank{ width:20px;text-align:center;font-weight:800;font-size:.82rem;color:var(--bs-secondary-color); }
        .lk-word{ width:74px;font-family:'JetBrains Mono',monospace;font-weight:700;letter-spacing:.1em; }
        .lk-bar{ flex:1;height:10px;border-radius:999px;background:var(--bs-tertiary-bg);overflow:hidden; }
        .lk-bar-fill{ height:100%;border-radius:999px;background:linear-gradient(90deg,var(--accent),var(--accent2));transition:width .5s ease; }
        .lk-row--top .lk-bar-fill{ background:linear-gradient(90deg,var(--wg),#8fd089); }
        .lk-pct{ width:50px;text-align:right;font-weight:700;font-size:.9rem;font-variant-numeric:tabular-nums; }

        /* History */
        .hist-row{ display:flex;align-items:center;gap:.8rem;margin-bottom:.55rem; }
        .hist-num{
            width:26px;height:26px;border-radius:50%;flex:none;
            background:var(--bs-tertiary-bg);display:flex;align-items:center;justify-content:center;
            font-size:.78rem;font-weight:800;color:var(--bs-secondary-color);
        }
        .hist-empty{ color:var(--bs-secondary-color);text-align:center;padding:1.75rem 0;font-size:.95rem; }

        .stat-pill{ font-size:.82rem;font-weight:700;padding:.5rem .85rem; }
        .legend-dot{ width:14px;height:14px;border-radius:4px;display:inline-block;margin-right:.35rem;vertical-align:-2px; }
    </style>
</head>
<body>
    {%app_entry%}
    <footer>{%config%}{%scripts%}{%renderer%}</footer>
</body>
</html>
'''


def section(label, *children):
    return [html.Div(label, className='sec-label mb-2'), *children]


header = dbc.Container(dbc.Row([
    dbc.Col(html.Div([
        html.Div('W', className='brand me-3'),
        html.Div([
            html.H1('Wordle Solver', className='fw-bold mb-0 h3'),
            html.Div('Your next-best guess, ranked by how likely each word is to be the answer.',
                     className='text-secondary small'),
        ]),
    ], className='d-flex align-items-center'), width='auto'),
    dbc.Col(html.Button(html.I(className='bi bi-moon-stars-fill'),
                        id='theme-button', className='icon-btn', title='Toggle dark mode'),
            className='ms-auto text-end', width='auto'),
], className='align-items-center justify-content-between'), fluid=True, className='px-0 mb-4')


recommendation = dbc.Card(dbc.CardBody([
    html.Div([
        html.Div('Recommended guess', className='sec-label'),
        html.Span(INIT[5], id='stats'),
    ], className='d-flex justify-content-between align-items-center mb-3'),
    html.Div(INIT[0], id='rec-tiles'),
    html.Div(INIT[1], id='rec-meta', className='text-center text-secondary mt-3 mb-0 fw-medium'),
]), id='rec-card', className=INIT[2] + ' mb-4')


input_card = dbc.Card(dbc.CardBody([
    *section('1 · Type the word you played',
             dbc.Input(id='current-guess', type='text', maxLength=5, autoComplete='off',
                       placeholder='—————', className='guess-input mb-4')),
    *section('2 · Tap each tile to match Wordle’s colours',
             html.Div([html.Div('', id={'type': 'in-tile', 'index': i},
                                 n_clicks=0, className='wtile wtile--in wtile--empty')
                       for i in range(5)], className='wtiles mb-2'),
             html.Div([
                 html.Span([html.Span(className='legend-dot', style={'background': 'var(--wa)'}), 'Absent']),
                 html.Span([html.Span(className='legend-dot', style={'background': 'var(--wy)'}), 'Present'], className='ms-3'),
                 html.Span([html.Span(className='legend-dot', style={'background': 'var(--wg)'}), 'Correct'], className='ms-3'),
             ], className='text-secondary small text-center mb-4')),
    dbc.Button([html.I(className='bi bi-check2-circle me-2'), 'Submit guess'],
               id='submit-button', className='btn-accent w-100 py-2 mb-2', disabled=True),
    dbc.Button([html.I(className='bi bi-arrow-counterclockwise me-2'), 'Reset'],
               id='reset-button', color='link', className='w-100 text-secondary text-decoration-none'),
]), className='app-card')


likely_card = dbc.Card(dbc.CardBody([
    html.Div('Most likely answers', className='sec-label mb-1'),
    html.Div('Ranked by how common the word is in everyday English.',
             className='text-secondary small mb-3'),
    html.Div(INIT[3], id='likely-panel'),
]), className='app-card mb-4')


history_card = dbc.Card(dbc.CardBody([
    html.Div('Guess history', className='sec-label mb-3'),
    html.Div(INIT[4], id='history-panel',
             style={'minHeight': '90px', 'maxHeight': '260px', 'overflowY': 'auto'}),
]), className='app-card')


app.layout = html.Div(dbc.Container([
    html.Link(id='theme-link', rel='stylesheet', href=LIGHT_THEME),
    header,
    recommendation,
    dbc.Row([
        dbc.Col(input_card, lg=5, className='mb-4'),
        dbc.Col([likely_card, history_card], lg=7),
    ], className='g-4'),
    html.P('Suggestions favour common words — perfect for the daily puzzle.',
           className='text-center text-secondary small mt-4 mb-0'),
    dcc.Store(id='game-state', data=initial_state()),
    dcc.Store(id='tile-states', data=['absent'] * 5),
    dcc.Store(id='theme-store', data='light'),
], fluid=True, className='py-4', style={'maxWidth': '1080px'}),
    className='app-bg py-3')


# --- Callbacks -------------------------------------------------------------

@app.callback(Output('submit-button', 'disabled'), Input('current-guess', 'value'))
def toggle_submit(value):
    return not (value and len(value) == 5 and value.isalpha())


@app.callback(
    Output('tile-states', 'data'),
    Input({'type': 'in-tile', 'index': ALL}, 'n_clicks'),
    Input('reset-button', 'n_clicks'),
    Input('submit-button', 'n_clicks'),
    State('tile-states', 'data'),
    prevent_initial_call=True,
)
def update_tiles(tile_clicks, reset_clicks, submit_clicks, states):
    """Cycle a tapped tile absent → present → correct; clear on submit/reset."""
    trigger = ctx.triggered_id
    states = list(states) if states else ['absent'] * 5
    if trigger in ('reset-button', 'submit-button'):
        return ['absent'] * 5
    if isinstance(trigger, dict) and trigger.get('type') == 'in-tile':
        i = trigger['index']
        states[i] = NEXT_STATE.get(states[i], 'present')
    return states


@app.callback(
    Output({'type': 'in-tile', 'index': ALL}, 'children'),
    Output({'type': 'in-tile', 'index': ALL}, 'className'),
    Input('current-guess', 'value'),
    Input('tile-states', 'data'),
)
def render_input_tiles(value, states):
    """Mirror the typed letters into the colourable input tiles."""
    value = (value or '').upper()
    states = states or ['absent'] * 5
    letters, classes = [], []
    for i in range(5):
        ch = value[i] if i < len(value) else ''
        st = states[i] if i < len(states) else 'absent'
        if not ch and st == 'absent':
            classes.append('wtile wtile--in wtile--empty')
        else:
            classes.append(f'wtile wtile--in wtile--{st}')
        letters.append(ch)
    return letters, classes


@app.callback(
    Output('game-state', 'data'),
    Output('rec-tiles', 'children'),
    Output('rec-meta', 'children'),
    Output('rec-card', 'className'),
    Output('likely-panel', 'children'),
    Output('history-panel', 'children'),
    Output('stats', 'children'),
    Output('current-guess', 'value'),
    Input('submit-button', 'n_clicks'),
    Input('reset-button', 'n_clicks'),
    State('game-state', 'data'),
    State('current-guess', 'value'),
    State('tile-states', 'data'),
    prevent_initial_call=True,
)
def update_game(submit_clicks, reset_clicks, game_state, guess, states):
    trigger = ctx.triggered_id

    if trigger == 'reset-button':
        gs = initial_state()
        rec_t, meta, cls, likely, hist, stats = build_outputs(gs)
        return gs, rec_t, meta, cls, likely, hist, stats, ''

    if trigger == 'submit-button' and guess and len(guess) == 5 and guess.isalpha():
        guess = guess.lower()
        result = ''.join(RESULT_OF[s] for s in (states or ['absent'] * 5))
        new_guesses = game_state['guesses'] + [[guess, result]]
        new_list = filter_word_list(ALL_WORDS, new_guesses)
        gs = {
            'word_list': new_list,
            'guesses': new_guesses,
            'solved': guess if result == 'GGGGG' else None,
        }
        rec_t, meta, cls, likely, hist, stats = build_outputs(gs)
        return gs, rec_t, meta, cls, likely, hist, stats, ''

    raise PreventUpdate


@app.callback(
    Output('theme-link', 'href'),
    Output('theme-button', 'children'),
    Output('theme-store', 'data'),
    Input('theme-button', 'n_clicks'),
    State('theme-store', 'data'),
    prevent_initial_call=True,
)
def toggle_theme(n_clicks, current):
    if current == 'dark':
        return LIGHT_THEME, html.I(className='bi bi-moon-stars-fill'), 'light'
    return DARK_THEME, html.I(className='bi bi-sun-fill'), 'dark'


if __name__ == '__main__':
    app.run(debug=False)
