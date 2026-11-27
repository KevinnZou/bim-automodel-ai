"""Browser credentials live only in the current Streamlit session."""
import os
import streamlit as st
from dotenv import load_dotenv
from bim_automodel.pipeline import ROOT
from bim_automodel.llm_config import ModelConfig, model_config


def clear_key():
    st.session_state['personal_deepseek_key'] = ''


def model_settings():
    load_dotenv(ROOT / '.env', override=False)
    with st.sidebar.expander('DeepSeek 设置', expanded=False):
        st.caption('每位使用者填写自己的官方 API Key。仅保留在当前网页会话的服务端内存中，不写入文件或导出包；勾选图纸发送许可后才用于建模。')
        use_host = False
        # Opt-in for a trusted single-user computer, never exposed by default.
        if os.getenv('BIM_ALLOW_SERVER_KEY') == '1':
            use_host = st.checkbox('使用本机 .env 配置（单机使用）', key='use_host_model_key')
        if use_host:
            config = model_config()
            st.caption('已选择本机配置。')
        else:
            key = st.text_input('DeepSeek API Key', type='password', key='personal_deepseek_key',
                                placeholder='sk-…')
            st.button('清除 Key', on_click=clear_key, key='clear_model_key')
            config = ModelConfig(api_key=key.strip())
            st.caption('模型：deepseek-flash · DeepSeek 官方接口')
        st.caption('已配置，调用时由官方接口校验。' if config.configured else '未配置 Key，仍可使用本地建模和示例。')
    return config
