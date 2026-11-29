"""Session credentials plus explicit persistence for a local desktop backend."""
import streamlit as st
from bim_automodel.pipeline import ROOT
from bim_automodel.llm_config import ModelConfig
from bim_automodel.local_credentials import saved_model_config,save_model_key,forget_model_key

ENV_PATH=ROOT/'.env'


def clear_key():
    st.session_state['personal_deepseek_key']=''
    st.session_state['use_host_model_key']=False
    try:
        local=st.get_option('server.address') in ('127.0.0.1','localhost','::1')
        if local:forget_model_key(ENV_PATH)
        st.session_state['model_key_notice']=('success','已清除本次 Key 和本机记忆。' if local else '已清除本次会话的 Key。')
    except (OSError,ValueError):
        st.session_state['model_key_notice']=('error','本次会话已停用 Key，但本机文件清除失败；请检查 .env 的写入权限。')


def save_key():
    try:
        save_model_key(ENV_PATH,st.session_state.get('personal_deepseek_key',''))
        st.session_state['use_host_model_key']=True
        st.session_state['personal_deepseek_key']=''
        st.session_state['model_key_notice']=('success','已保存到本机，下次启动自动载入。')
    except (OSError,ValueError):
        st.session_state['model_key_notice']=('error','保存失败，请填写 Key 并检查项目目录的写入权限；本次会话仍可使用已填写的 Key。')


def model_settings():
    local=st.get_option('server.address') in ('127.0.0.1','localhost','::1')
    try:
        saved=saved_model_config(ENV_PATH) if local else None
    except (OSError,ValueError):
        saved=None
    with st.sidebar.expander('DeepSeek 设置',expanded=False):
        st.caption('填写自己的官方 API Key。单机运行可保存到本机，重启后自动载入；调用图纸分析仍需勾选本次发送许可。')
        notice=st.session_state.pop('model_key_notice',None)
        if notice:getattr(st,notice[0])(notice[1])
        use_host=False
        if saved:
            if 'use_host_model_key' not in st.session_state:st.session_state['use_host_model_key']=True
            use_host=st.checkbox('使用已保存的本机 Key',key='use_host_model_key')
        if use_host:
            config=saved
            st.caption('已从本机载入。取消勾选可更换 Key。')
        else:
            key=st.text_input('DeepSeek API Key',type='password',key='personal_deepseek_key',placeholder='sk-…')
            config=ModelConfig(api_key=key.strip())
            st.button('保存到本机',on_click=save_key,key='save_model_key',disabled=not local or not key.strip())
        st.button('清除 Key',on_click=clear_key,key='clear_model_key')
        st.caption('本机记忆保存在运行平台电脑的 .env 中，不进入 Git 或交接包；请勿手动分享该文件。' if local else '共享访问模式下不提供本机保存；未保存的 Key 只保留在当前会话。')
        st.caption('模型：deepseek-flash · DeepSeek 官方接口')
        st.caption('已配置，调用时由官方接口校验。' if config.configured else '未配置 Key，仍可使用本地建模和示例。')
    return config
