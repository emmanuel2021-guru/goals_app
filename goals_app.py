# %%writefile goals_app.py
import streamlit as st
import pandas as pd
import numpy as np
from curl_cffi import requests
from concurrent.futures import ThreadPoolExecutor
import time
import random
from datetime import datetime, timedelta

# --- CONFIG ---
st.set_page_config(page_title="Goal Markets Pro", page_icon="⚽", layout="wide")

# --- STEALTH API ENGINE ---
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
]

def get_headers():
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Referer": "https://www.sofascore.com/",
        "Origin": "https://www.sofascore.com",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
    }

def fetch_with_retry(url, retries=3):
    for i in range(retries):
        try:
            time.sleep(random.uniform(0.3, 0.7))
            resp = requests.get(url, headers=get_headers(), impersonate="chrome120", timeout=15)
            if resp.status_code == 200: return resp.json()
            elif resp.status_code == 404: return None 
            elif resp.status_code == 403:
                time.sleep(3)
                continue
        except Exception:
            time.sleep(1)
            continue
    return None

# --- FETCHERS ---
def fetch_schedule_single_date(date_str):
    base_url = f"https://api.sofascore.com/api/v1/sport/football/scheduled-events/{date_str}"
    inverse_url = f"https://api.sofascore.com/api/v1/sport/football/scheduled-events/{date_str}/inverse"
    events = []
    data = fetch_with_retry(base_url)
    if data: events.extend(data.get('events', []))
    data_inv = fetch_with_retry(inverse_url)
    if data_inv: events.extend(data_inv.get('events', []))
    return events

@st.cache_data(show_spinner=False)
def fetch_schedule(target_date, include_adjacent=False):
    dates_to_fetch = [target_date]
    if include_adjacent:
        dates_to_fetch.append(target_date - timedelta(days=1))
        dates_to_fetch.append(target_date + timedelta(days=1))
    all_events = []
    seen_ids = set()
    for d in dates_to_fetch:
        d_str = d.strftime("%Y-%m-%d")
        events = fetch_schedule_single_date(d_str)
        for e in events:
            if e['id'] not in seen_ids:
                seen_ids.add(e['id'])
                all_events.append(e)
    return sorted(all_events, key=lambda x: x['startTimestamp'])

def fetch_event_details(event_id):
    url = f"https://api.sofascore.com/api/v1/event/{event_id}"
    data = fetch_with_retry(url)
    return data.get('event', {}) if data else {}

def fetch_h2h_custom(custom_id):
    if not custom_id: return []
    url = f"https://api.sofascore.com/api/v1/event/{custom_id}/h2h/events"
    data = fetch_with_retry(url)
    if data:
        events = data.get('events', [])
        return [e for e in events if 'friendly' not in e.get('tournament', {}).get('name', '').lower()]
    return []

def fetch_team_history_deep(team_id):
    all_events = []
    def fetch_page(p):
        url = f"https://api.sofascore.com/api/v1/team/{team_id}/events/last/{p}"
        data = fetch_with_retry(url, retries=2)
        return data.get('events', []) if data else []

    with ThreadPoolExecutor(max_workers=3) as ex:
        results = list(ex.map(fetch_page, range(5)))
    
    for res in results: all_events.extend(res)
    
    seen = set()
    unique_events = []
    for e in all_events:
        if e['id'] not in seen:
            if 'friendly' in e.get('tournament', {}).get('name', '').lower(): continue
            seen.add(e['id'])
            unique_events.append(e)
    return sorted(unique_events, key=lambda x: x['startTimestamp'], reverse=True)

# --- GOAL LOGIC ENGINES ---

def get_regular_time_score(score_dict):
    """
    Extracts the goals scored during 90 minutes (Regular Time).
    Excludes Penalty Shootouts and Extra Time to align with standard betting rules.
    """
    if not score_dict:
        return 0
    try:
        # Priority: 'normaltime' represents the score strictly at the end of 90 mins
        if 'normaltime' in score_dict and isinstance(score_dict['normaltime'], int):
            return score_dict['normaltime']
        
        # Fallback: Subtract penalty shootout goals from the total current score
        current = score_dict.get('current', 0)
        penalties = score_dict.get('penalties', 0)
        return current - penalties
    except:
        return 0

def get_recent_goal_stats(events, team_id, is_home_form):
    """
    Calculates detailed goal stats for the last 5 matches.
    """
    relevant = []
    for e in events:
        is_home_match = str(e.get('homeTeam', {}).get('id')) == str(team_id)
        if (is_home_form and is_home_match) or (not is_home_form and not is_home_match):
            relevant.append(e)
            
    recent_5 = relevant[:5]
    if len(recent_5) < 3: return 0, 0, 0, 0, 0 # Not enough data
    
    matches_scored = 0
    matches_conceded = 0
    total_goals_game = 0
    matches_btts = 0
    matches_o25 = 0
    
    for e in recent_5:
        try:
            # FIX: Use safe score extractor to avoid counting penalties
            h = get_regular_time_score(e.get('homeScore', {}))
            a = get_regular_time_score(e.get('awayScore', {}))
            total = h + a
            
            # Map stats
            is_h = str(e['homeTeam']['id']) == str(team_id)
            my_s = h if is_h else a
            op_s = a if is_h else h
            
            if my_s > 0: matches_scored += 1
            if op_s > 0: matches_conceded += 1
            if my_s > 0 and op_s > 0: matches_btts += 1
            if total > 2.5: matches_o25 += 1
            total_goals_game += total
        except: continue
        
    avg_total_goals = total_goals_game / len(recent_5)
    
    return matches_scored, matches_conceded, matches_btts, matches_o25, avg_total_goals

def get_avg_goals(events, team_id, is_home_form):
    relevant = []
    for e in events:
        is_home_match = str(e.get('homeTeam', {}).get('id')) == str(team_id)
        if (is_home_form and is_home_match) or (not is_home_form and not is_home_match):
            relevant.append(e)
    relevant = relevant[:20] 
    if not relevant: return 0.0
    total = 0
    count = 0
    for e in relevant:
        try:
            # FIX: Use safe score extractor
            h = get_regular_time_score(e.get('homeScore', {}))
            a = get_regular_time_score(e.get('awayScore', {}))
            total += (h if str(e['homeTeam']['id']) == str(team_id) else a)
            count += 1
        except: pass
    return total / count if count > 0 else 0.0

def analyze_goals_logic(target_event, h2h_events, home_history, away_history):
    t1_id = target_event['homeTeam']['id']
    t2_id = target_event['awayTeam']['id']
    
    # 1. Get Base Stats (Long Term)
    h_avg_scored = get_avg_goals(home_history, t1_id, True)
    a_avg_scored = get_avg_goals(away_history, t2_id, False)
    
    # 2. Get Recent Momentum (Last 5 Venue Specific)
    h_sc, h_cn, h_btts, h_o25, h_avg_total = get_recent_goal_stats(home_history, t1_id, True)
    a_sc, a_cn, a_btts, a_o25, a_avg_total = get_recent_goal_stats(away_history, t2_id, False)
    
    # 3. H2H Stats
    h2h_o15 = 0
    h2h_o25 = 0
    h2h_btts = 0
    h2h_draws = 0 
    recent_h2h = h2h_events[:5]
    
    for g in recent_h2h:
        try:
            # FIX: Use safe score extractor
            s1 = get_regular_time_score(g.get('homeScore', {}))
            s2 = get_regular_time_score(g.get('awayScore', {}))
            total = s1 + s2
            
            if total > 1.5: h2h_o15 += 1
            if total > 2.5: h2h_o25 += 1
            if s1 > 0 and s2 > 0: h2h_btts += 1
            if s1 == s2: h2h_draws += 1
        except: continue
        
    predictions = []
    reasons = []
    
    # --- LOGIC GATES ---
    
    # Realistic Expectancy (Recent Form)
    blend_expectancy = (h_avg_total + a_avg_total) / 2
    
    # Frequent Draw Check (The "Draw Trap")
    h2h_deadlock = h2h_draws >= 3
    
    # --- PREDICTION 1: RELAXED OVER 1.5 ---
    p1_avg = blend_expectancy >= 2.25
    p1_h2h = (h2h_o15 >= 3) or (not recent_h2h) 
    p1_active = (h_sc >= 3 or h_cn >= 3) and (a_sc >= 3 or a_cn >= 3)
    
    if p1_avg and p1_h2h and p1_active and (not h2h_deadlock):
        predictions.append("🔥 Over 1.5 Goals")
        reasons.append(f"Exp. Goals {blend_expectancy:.2f}. Active teams. No H2H Deadlock.")

    # --- PREDICTION 2: BTTS (YES) ---
    p2_home_leaky = h_cn >= 3
    p2_away_leaky = a_cn >= 3
    p2_home_score = h_sc >= 3
    p2_away_score = a_sc >= 3
    p2_h2h = (h2h_btts >= 2) or (not recent_h2h)
    
    if (p2_home_leaky or p2_home_score) and (p2_away_leaky or p2_away_score) and p2_h2h:
        if h_cn >= 2 and a_cn >= 2 and (not h2h_deadlock): 
            predictions.append("⚽ Both Teams To Score")
            reasons.append(f"Both teams active & leaky. H2H open.")

    # --- PREDICTION 3: OVER 2.5 GOALS ---
    p3_avg = blend_expectancy >= 2.85
    p3_trend = (h_o25 >= 3 and a_o25 >= 3) 
    p3_h2h = (h2h_o25 >= 2) or (not recent_h2h)
    
    if p3_avg and p3_trend and p3_h2h and (not h2h_deadlock):
        predictions.append("🥅 Over 2.5 Goals")
        reasons.append(f"High Scoring Trend. Exp: {blend_expectancy:.2f}. No H2H Deadlock.")

    # --- PREDICTION 4: BTTS + OVER 2.5 (COMBO) ---
    if ("⚽ Both Teams To Score" in predictions) and ("🥅 Over 2.5 Goals" in predictions):
        predictions.append("💎 BTTS & Over 2.5 Goals")
        reasons.append("Perfect Storm: High scoring stats + Leaky defenses overlap.")

    # =========================================================================
    # 💎 THE DIAMOND MINING RECOMMENDATION ENGINE
    # =========================================================================
    recommendation = "❌ SKIP / NO VALUE" # Default
    rec_reason = "Does not meet Diamond Criteria."
    
    # 1. NO FRIENDLIES RULE
    is_friendly = False
    tourn_name = target_event.get('tournament', {}).get('name', '').lower()
    if 'friendly' in tourn_name:
        is_friendly = True
        recommendation = "❌ SKIP (Friendly)"
        rec_reason = "Friendly matches are too volatile for serious betting."
        
    if not is_friendly and predictions:
        
        # 3. LEAKY BOTH SIDES CHECK (For BTTS context)
        # Rule: Both Home & Away BTTS Rate >= 3/5
        btts_qualified = (h_btts >= 3) and (a_btts >= 3)
        
        # 4. EXPECTED GOALS THRESHOLD
        exp_high = blend_expectancy > 3.20
        exp_med = blend_expectancy > 2.60
        
        # 5. SAFETY DOWN / DOUBLE CONFIRMATION LOGIC
        
        # Scenario A: BTTS & Over 2.5 Predicted
        if "💎 BTTS & Over 2.5 Goals" in predictions:
            if exp_high and btts_qualified:
                recommendation = "💎 DIAMOND PICK: Over 1.5 Goals"
                rec_reason = "Safety Buffer Applied. System predicts 3+ goals & BTTS. Over 1.5 is the Banker."
            elif exp_med:
                recommendation = "✅ SAFE PICK: Over 1.5 Goals"
                rec_reason = "Good scoring stats, but BTTS/Leaky metrics not perfect. Playing safe."
                
        # Scenario B: Over 2.5 Predicted (but not Combo)
        elif "🥅 Over 2.5 Goals" in predictions:
            if exp_high:
                recommendation = "💎 DIAMOND PICK: Over 1.5 Goals"
                rec_reason = "Double Confirmation Strategy. Model expects 3 goals, we bet on 2."
            else:
                recommendation = "⚠️ SKIP (Exp Goals Low)"
                rec_reason = f"Exp Goals {blend_expectancy:.2f} is below 3.20 threshold for O2.5/Safety plays."
        
        # Scenario C: Only BTTS Predicted
        elif "⚽ Both Teams To Score" in predictions:
            if btts_qualified and exp_med:
                recommendation = "✅ PICK: Both Teams To Score"
                rec_reason = "Passed 'Leaky Both Sides' check (Both >= 3/5 BTTS Rate)."
            else:
                recommendation = "⚠️ SKIP (Defense Risk)"
                rec_reason = "One team has a tight defense (< 3/5 BTTS Rate). Risk of 1-0 or 2-0."
                
        # Scenario D: Only Over 1.5 Predicted
        elif "🔥 Over 1.5 Goals" in predictions:
            if exp_med:
                recommendation = "✅ PICK: Over 1.5 Goals"
                rec_reason = "Exp Goals > 2.60 validates the Over 1.5 signal."
            else:
                recommendation = "❌ SKIP (Too Tight)"
                rec_reason = f"Exp Goals {blend_expectancy:.2f} is < 2.60. Risk of 1-0 or 0-1."

    stats = {
        'Exp Goals': blend_expectancy,
        'Home O2.5': f"{h_o25}/5",
        'Away O2.5': f"{a_o25}/5",
        'Home BTTS': f"{h_btts}/5",
        'Away BTTS': f"{a_btts}/5",
        'H2H O1.5': f"{h2h_o15}/5"
    }
    
    return predictions, reasons, stats, recommendation, rec_reason

# --- UI ---
with st.sidebar:
    st.header("📅 Goal Hunter Config")
    sel_date = st.date_input("Select Date", datetime.now())
    expanded = st.checkbox("Include Adjacent Days", value=False)
    if st.button("Refresh Data"):
        st.cache_data.clear()
        st.rerun()

params = st.query_params
match_id_param = params.get("match_id", None)

if match_id_param:
    if st.button("⬅️ Back to List"):
        st.query_params.clear()
        st.rerun()
        
    with st.spinner("Mining for Diamonds..."):
        details = fetch_event_details(match_id_param)
        if details:
            t1 = details.get('homeTeam', {}).get('name', 'Home')
            t2 = details.get('awayTeam', {}).get('name', 'Away')
            cid = details.get('customId')
            
            st.title(f"{t1} vs {t2}")
            
            with ThreadPoolExecutor(max_workers=3) as ex:
                f_h2h = ex.submit(fetch_h2h_custom, cid)
                f_home = ex.submit(fetch_team_history_deep, details['homeTeam']['id'])
                f_away = ex.submit(fetch_team_history_deep, details['awayTeam']['id'])
                h2h_d, home_d, away_d = f_h2h.result(), f_home.result(), f_away.result()
            
            if home_d and away_d:
                preds, reasons, stats, rec, rec_reason = analyze_goals_logic(details, h2h_d, home_d, away_d)
                
                st.subheader("🏆 Recommended Bet (Diamond Filter)")
                
                rec_color = "green" if "💎" in rec or "✅" in rec else "red"
                if "⚠️" in rec: rec_color = "orange"
                
                st.markdown(f"""
                <div style="background-color: #262730; padding: 20px; border-radius: 10px; border-left: 10px solid {rec_color};">
                    <h2 style="margin:0; color: white;">{rec}</h2>
                    <p style="margin: 5px 0 0 0; color: #ccc;"><i>{rec_reason}</i></p>
                </div>
                """, unsafe_allow_html=True)
                
                st.divider()
                st.subheader("⚙️ Logic Analysis")
                if preds:
                    for p, r in zip(preds, reasons):
                        if "💎" in p: st.success(f"### {p}\n{r}")
                        else: st.info(f"**{p}**\n{r}")
                else:
                    st.warning("No logic triggers met.")
                    
                st.divider()
                st.subheader("📊 Key Metrics (Last 5 Games)")
                c1, c2, c3 = st.columns(3)
                c1.metric("Expected Goals", f"{stats['Exp Goals']:.2f}")
                c2.metric("Home O2.5 Rate", stats['Home O2.5'])
                c3.metric("Away O2.5 Rate", stats['Away O2.5'])
                
                c4, c5, c6 = st.columns(3)
                c4.metric("H2H Over 1.5", stats['H2H O1.5'])
                c5.metric("Home BTTS Rate", stats['Home BTTS'])
                c6.metric("Away BTTS Rate", stats['Away BTTS'])

else:
    st.title("⚽ Goal Markets Pro")
    if sel_date:
        with st.spinner("Scanning..."):
            raw = fetch_schedule(sel_date, expanded)
        
        if raw:
            data = []
            for e in raw:
                t1 = e.get('homeTeam', {}).get('name', 'Unknown')
                t2 = e.get('awayTeam', {}).get('name', 'Unknown')
                dt_obj = datetime.fromtimestamp(e['startTimestamp'])
                full_league = f"{e.get('tournament', {}).get('category', {}).get('name')} - {e.get('tournament', {}).get('name')}"
                
                data.append({
                    "Date": dt_obj.strftime("%Y-%m-%d"),
                    "Time": dt_obj.strftime("%H:%M"),
                    "League": full_league,
                    "Home": t1, "Away": t2,
                    "Analyze": f"/?match_id={e['id']}",
                    "Selection": full_league
                })
            
            df = pd.DataFrame(data)
            unq = sorted(df['Selection'].unique())
            sel_l = st.multiselect("Filter League", unq)
            
            if sel_l: df = df[df['Selection'].isin(sel_l)]
            
            st.dataframe(
                df, 
                column_config={"Analyze": st.column_config.LinkColumn("Action", display_text="🔥 Analyze")},
                hide_index=True, use_container_width=True
            )