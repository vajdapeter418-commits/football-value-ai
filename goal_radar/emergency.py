"""Private, synthetic-only Streamlit control. Never exposes an HTTP route."""
import hmac
import json
from datetime import datetime, timezone

import streamlit as st

from odds_radar.budget import begin_write, _get, _set
from odds_radar.cloud import CloudStore
from odds_radar.trial import KEY, STOP, halt


def persist(store, trial_id, password):
    from odds_radar_ui import secret
    expected = secret('RADAR_OFFLINE_OWNER')
    if (len(expected.strip()) < 16 or expected == secret('ODDS_RADAR_PASSCODE')
            or not hmac.compare_digest(password.encode(), expected.encode())):
        raise PermissionError
    if not isinstance(store, CloudStore):
        raise ValueError
    with store.connect() as db:
        begin_write(db)
        state = json.loads(_get(db, KEY))
        if state['id'] != trial_id or state['synthetic'] is not True:
            raise ValueError
        now = datetime.now(timezone.utc)
        halt(db, now)
        if not _get(db, KEY + ':owner_stop'):
            _set(db, KEY + ':owner_stop', json.dumps(dict(
                operator='offline-owner', trial=trial_id, at=now.isoformat())))
        stamp = _get(db, STOP)
    if not stamp or store.setting(STOP) != stamp:
        raise RuntimeError


def control(store, state):
    if not isinstance(store, CloudStore) or state['synthetic'] is not True:
        return
    with st.form('stop_' + state['id'], clear_on_submit=True):
        password = st.text_input('Külön tulajdonosi kód', type='password')
        confirm = st.checkbox('Megerősítem a próba végleges leállítását')
        st.markdown("""<style>
        div[data-testid="stForm"]:has(input[type=password]) button[kind="primaryFormSubmit"],
        div[data-testid="stForm"]:has(input[type=password]) [data-testid="stBaseButton-primaryFormSubmit"] {
            background:#ba101d!important;color:white!important;min-height:54px;width:100%
        }</style>""", unsafe_allow_html=True)
        if not st.form_submit_button('VÉSZLEÁLLÍTÁS', type='primary', use_container_width=True):
            return
    if not confirm:
        st.warning('Külön megerősítés szükséges.')
        return
    try:
        persist(store, state['id'], password)
    except PermissionError:
        st.error('A tulajdonosi hitelesítés sikertelen.')
    except Exception:
        st.error('A STOP nem igazolható. A gyűjtő még működhet. Ellenőrizd újra!')
    else:
        st.rerun()
