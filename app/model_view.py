"""Keep the camera when Streamlit remounts a chart after its spec changes."""
from hashlib import sha256
from pathlib import Path
import streamlit as st
from streamlit.components.v2 import component

_camera_memory = component('bim_camera_memory',js=Path(__file__).with_name('view_camera.js').read_text(),isolate_styles=False)


def model_chart(fig, key):
    container='model-view-'+sha256(key.encode()).hexdigest()[:16]
    scope=sha256((key+'|'+str(fig.layout.uirevision)).encode()).hexdigest()
    with st.container(key=container,gap=None):
        st.plotly_chart(fig,width='stretch',key=key,config={'displaylogo':False,'scrollZoom':True})
        _camera_memory(key='camera-'+container,data={'container':container,'scope':scope})
