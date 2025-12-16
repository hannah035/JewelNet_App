import streamlit as st
from agent_backend import JewelAgent
import time
import streamlit.components.v1 as components

# 1. 頁面設定
st.set_page_config(page_title="Jewel Net AI", page_icon="💎", layout="wide")

st.title("💎 Jewel Net: AI Sci-Fi Librarian")
st.markdown("Ask me anything about Science Fiction books, genres, or authors!")

# 2. 初始化 Agent (使用快取，避免每次重跑)
@st.cache_resource
def get_agent():
    api_key = st.secrets["OPENROUTER_API_KEY"]
    agent = JewelAgent(api_key)
    with st.spinner("Loading Knowledge Graph & Ontology..."):
        count = agent.load_graph()
    return agent, count

agent, triple_count = get_agent()

# 顯示側邊欄資訊
with st.sidebar:
    st.success(f"Knowledge Graph Active\nNodes Loaded: {triple_count}")
    st.info("💡 Try asking:\n- 'Recommend Cyberpunk books'\n- 'I like aliens! What would you recommend?'\n- 'Are there any books about wars?'")
    if st.button("Clear Chat History"):
        st.session_state.messages = []

# 3. 初始化聊天紀錄
if "messages" not in st.session_state:
    st.session_state.messages = [{"role": "assistant", "content": "Hello! I am connected to the Jewel Net Knowledge Graph. How can I help you navigate the Sci-Fi universe?"}]

# 4. 顯示聊天紀錄
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

# 5. 處理使用者輸入
if user_input := st.chat_input("Type your question here..."):
    # 顯示使用者訊息
    st.session_state.messages.append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)

    # Agent 思考與回答
    with st.chat_message("assistant"):
        message_placeholder = st.empty()
        full_response = ""
        
        # Phase 1: Reasoning
        with st.status("Thinking...", expanded=True) as status:
            st.write("🧠 Analyzing intent & Mapping concepts...")
            llm_output = agent.generate_sparql(user_input)
            
            if llm_output:
                intent = llm_output.get('intent')
                genre = llm_output.get('mapped_genre')
                sparql = llm_output.get('sparql')
                
                st.write(f"💡 **Intent:** {intent}")
                st.write(f"🔗 **Mapped Concept:** `{genre}`")
                
                # Phase 2: Execution
                st.write("🔍 Executing SPARQL Query...")
                results = agent.execute_query(sparql)
                
                if isinstance(results, list):
                    st.write(f"✅ Found {len(results)} results.")
                else:
                    st.write("❌ Query Execution Failed.")
                
                status.update(label="Reasoning Complete", state="complete", expanded=False)
            else:
                st.error("Failed to generate query.")
                st.stop()

        # Phase 3: Synthesis & Visualization
        if isinstance(results, list) and len(results) > 0:
            # 1. 產生文字回答
            response_text = agent.synthesize_response(user_input, results)
            
            # 2. 產生互動圖表 (新增這段)
            with st.status("🎨 Generating Interactive Graph...", expanded=False):
                html_data = agent.generate_interactive_graph(results)
            
        elif isinstance(results, list) and len(results) == 0:
            response_text = "I searched using the concept `" + str(genre) + "` but found no books."
            html_data = None
        else:
            response_text = "Error executing query."
            html_data = None

        # 顯示文字回答 (打字機效果)
        for chunk in response_text.split():
            full_response += chunk + " "
            time.sleep(0.01)
            message_placeholder.markdown(full_response + "▌")
        message_placeholder.markdown(full_response)
        
        # 顯示圖表 (如果有產生成功)
        if html_data:
            st.markdown("### 🕸️ Knowledge Graph Visualization")
            # 使用 components.html 嵌入 PyVis 產生的 HTML
            components.html(html_data, height=520, scrolling=False)
            st.caption("✨ Tips: You can drag nodes, zoom in/out, and click to highlight connections.")

    # 儲存對話紀錄
    # 注意：Streamlit 的 session_state 很難存 HTML object，
    # 所以通常歷史紀錄只存文字，圖表只顯示在當下，或者你需要把 HTML 也存進 session_state
    st.session_state.messages.append({"role": "assistant", "content": full_response})