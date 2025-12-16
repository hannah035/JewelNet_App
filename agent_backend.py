import rdflib
import owlrl
import requests
import json
import os
import streamlit as st
import networkx as nx
from pyvis.network import Network
import tempfile

# 定義標準 Prefix
SPARQL_PREFIXES = """
PREFIX : <http://example.org/jewelnet/>
PREFIX schema: <http://schema.org/>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX dcterms: <http://purl.org/dc/terms/>
"""

class JewelAgent:
    def __init__(self, api_key):
        self.api_key = api_key
        self.g = None
        self.valid_genres = []

    def load_graph(self):
        """載入圖譜並執行推理 (只執行一次)"""
        self.g = rdflib.Graph()
        files = [
            "data_scifi/scifi_authors.ttl",
            "data_scifi/scifi_books_enriched_llm.ttl",
            "data_scifi/scifi_concepts.ttl",
            "ontology/scifi_ontology.ttl"
        ]
        
        for f in files:
            try:
                self.g.parse(f, format="turtle")
            except Exception as e:
                st.error(f"Error loading {f}: {e}")

        # OWL 推理
        owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(self.g)
        
        # 提取合法類型
        genres = set()
        SKOS = rdflib.Namespace("http://www.w3.org/2004/02/skos/core#")
        for s, p, o in self.g.triples((None, SKOS.prefLabel, None)):
            genres.add(str(o))
        self.valid_genres = sorted(list(genres))
        
        return len(self.g)

    def call_llm(self, messages, json_mode=False):
        """呼叫 LLM"""
        payload = {
            "model": "openai/gpt-4o",
            "messages": messages
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
            
        try:
            response = requests.post(
                url="https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json"
                },
                data=json.dumps(payload)
            )
            return response.json()['choices'][0]['message']['content']
        except Exception as e:
            return None

    def generate_sparql(self, user_question):
        """
        V4.5 最終版：層級感知 + 防幻覺 + 去重
        """
        valid_genre_str = ", ".join(self.valid_genres)
        
        system_prompt = f"""
        Role: Senior SPARQL Developer for the internal 'JewelNet' Knowledge Graph.
        
        [SCHEMA CONTEXT - STRICTLY ENFORCED]
        - Base URI: <http://example.org/jewelnet/> (Prefix :)
        - Classes: :Book, :Author, skos:Concept
        - Relationships: :hasGenre, :writtenBy
        - Property: schema:name (Use this for Book Titles and Author Names. DO NOT use rdfs:label)
        - Property: skos:prefLabel (Use this for Genre Names)
        
        [GENRE DICTIONARY]
        Valid Genres: [{valid_genre_str}]
        
        [FORBIDDEN VOCABULARY]
        - DO NOT use 'wdt:', 'wd:', 'P136', 'Q...'. (This is NOT Wikidata)
        - DO NOT use 'dcterms:title'. 
        
        Task:
        1. Analyze user intent.
        2. Map descriptive phrases to the CLOSEST Genre from the list.
        3. Generate SPARQL.
        
        [HIERARCHY RULE - CRITICAL]
        When filtering by Genre, DO NOT check the genre label directly. 
        Instead, check if the book's genre is a SUB-GENRE of the target using 'skos:broader*'.
        
        [SPARQL CONSTRUCTION RULES]
        1. DO NOT write PREFIX lines.
        2. Start with 'SELECT DISTINCT ?book ?bookName ?authorName WHERE ...' (Use DISTINCT to prevent duplicates).
        3. ALWAYS include author information:
           ?book :writtenBy ?author .
           ?author schema:name ?authorName .
        4. ALWAYS use this pattern for genre filtering:
           ?book :hasGenre ?specificGenre .
           ?specificGenre skos:broader* ?broadGenre . 
           ?broadGenre skos:prefLabel ?genreLabel .
           FILTER regex(?genreLabel, "MappedGenre", "i")
        
        Output JSON Format:
        {{
          "intent": "search/stats",
          "mapped_genre": "GenreName",
          "sparql": "SELECT DISTINCT ?book ?bookName ?authorName ..."
        }}
        """
        
        response = self.call_llm([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_question}
        ], json_mode=True)
        
        if response:
            try:
                result = json.loads(response)
                
                # 處理 SPARQL 字串
                raw_sparql = result.get('sparql', '')
                
                # 移除 LLM 可能雞婆寫的 PREFIX
                lines = raw_sparql.split('\n')
                clean_lines = [line for line in lines if not line.strip().upper().startswith("PREFIX")]
                body_sparql = "\n".join(clean_lines)
                
                # 加上標準 Prefix
                # 注意：這裡的 SPARQL_PREFIXES 變數必須在 agent_backend.py 最上面定義好
                final_sparql = SPARQL_PREFIXES + "\n" + body_sparql
                result['sparql'] = final_sparql
                
                return result
            except json.JSONDecodeError:
                return None
        return None

    def execute_query(self, sparql):
        """Phase 2: Execution"""
        try:
            results = list(self.g.query(sparql))
            unique_results = sorted(list(set(results)))
            return unique_results
        except Exception as e:
            return str(e)

    def synthesize_response(self, user_question, results):
        """Phase 3: Synthesis"""
        # 簡單處理數據格式
        if isinstance(results, str): # Error message
            return f"I encountered an error executing the query: {results}"
        
        # 處理包含書名和作者名的結果
        clean_data = []
        for row in results[:20]:
            if len(row) >= 3:  # ?book ?bookName ?authorName
                book_name = str(row[1])
                author_name = str(row[2])
                clean_data.append(f"{book_name} by {author_name}")
            elif len(row) >= 2:  # 只有 ?book ?bookName
                book_name = str(row[1])
                clean_data.append(book_name)
            else:  # 只有 URI
                clean_data.append(str(row[0]).split('/')[-1])
        
        count = len(results)
        
        system_prompt = "You are a Sci-Fi Librarian. Summarize the results engagingly."
        user_prompt = f"User: {user_question}\nFound {count} items: {clean_data}"
        
        return self.call_llm([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ])
    
    # 在 agent_backend.py 的 JewelAgent class 裡面

    def generate_interactive_graph(self, sparql_results):
        """
        [升級版] 將 SPARQL 結果轉換為 PyVis 互動圖表 HTML
        新增功能：顯示概念層級 (skos:broader)
        """
        if not sparql_results or isinstance(sparql_results, str):
            return None

        G = nx.DiGraph() # 改用有向圖 (DiGraph) 以便顯示箭頭

        # 定義 Namespace
        JEWEL = rdflib.Namespace("http://example.org/jewelnet/")
        SKOS = rdflib.Namespace("http://www.w3.org/2004/02/skos/core#")
        SCHEMA = rdflib.Namespace("http://schema.org/")

        # 用來記錄需要進一步探索層級的 Genre URI
        genres_to_explore = set()
        processed_nodes = set()

        # --- 第一階段：畫出搜尋結果的書本、作者與直接類型 ---
        for row in sparql_results[:15]:
            # SPARQL 現在回傳三個變數 (?book, ?bookName, ?authorName)
            # row 格式: (book_uri_ref, book_name_literal, author_name_literal)
            
            if len(row) < 2: continue # 防呆機制
            
            book_uri_ref = row[0] # 這是 URI (節點 ID)
            book_name_literal = row[1] # 這是書名 (文字)
            # row[2] 是作者名 (文字) - 稍後用於顯示
            
            book_uri = str(book_uri_ref)
            book_label = str(book_name_literal)

            # === DEBUG START (你可以留著確認這次是不是 URI) ===
            print(f"\n🔍 Debugging Graph for Book URI: {book_uri}")
            # ==================================================

            if book_uri in processed_nodes: continue

            # 1. 畫書本 (中心節點)
            G.add_node(book_uri, label=book_label, title="Book", color="#3498db", shape="dot", size=25)
            processed_nodes.add(book_uri)
            
            # 2. 畫作者 (綠色)
            # 注意：這裡一定要用 book_uri_ref (URI 物件) 去查，不能用字串
            for author_ref in self.g.objects(book_uri_ref, JEWEL.writtenBy):
                author_uri = str(author_ref)
                if author_uri not in processed_nodes:
                    # 嘗試抓取作者名字
                    author_name = str(self.g.value(author_ref, SCHEMA.name))
                    if not author_name or author_name == "None": 
                        author_name = author_uri.split('/')[-1] # 抓不到就用 URI 代替
                    
                    G.add_node(author_uri, label=author_name, title="Author", color="#2ecc71", shape="box")
                    processed_nodes.add(author_uri)
                
                G.add_edge(author_uri, book_uri, color="#bdc3c7", title="writtenBy", arrows="to")

            # 3. 畫直接類型 (紅色)
            for genre_ref in self.g.objects(book_uri_ref, JEWEL.hasGenre):
                genre_uri = str(genre_ref)
                genres_to_explore.add(genre_ref) # 加入待探索集合

                if genre_uri not in processed_nodes:
                    genre_label = str(self.g.value(genre_ref, SKOS.prefLabel))
                    G.add_node(genre_uri, label=genre_label, title="Genre", color="#e74c3c", shape="diamond")
                    processed_nodes.add(genre_uri)
                
                G.add_edge(book_uri, genre_uri, color="#bdc3c7", title="hasGenre", arrows="to")

        # # --- 第二階段：探索並畫出概念層級 (skos:broader) ---
        # # 這裡我們只往上找一層，避免圖變得過於巨大
        # processed_broader = set()
        
        # for genre_ref in list(genres_to_explore):
        #     genre_uri = str(genre_ref)
            
        #     # 找出它的父概念 (Broader Concepts)
        #     for broader_ref in self.g.objects(genre_ref, SKOS.broader):
        #         broader_uri = str(broader_ref)
                
        #         # 如果這個父節點還沒畫過，就畫出來 (使用深紅色區分)
        #         if broader_uri not in processed_nodes:
        #             broader_label = str(self.g.value(broader_ref, SKOS.prefLabel))
        #             G.add_node(broader_uri, label=broader_label, title="Broader Genre", color="#c0392b", shape="diamond", size=20)
        #             processed_nodes.add(broader_uri)
                
        #         # 加入層級邊: SubGenre -> broader -> ParentGenre (黃色箭頭)
        #         edge_key = (genre_uri, broader_uri)
        #         if edge_key not in processed_broader:
        #             G.add_edge(genre_uri, broader_uri, color="#f1c40f", label="broader", arrows="to", width=2)
        #             processed_broader.add(edge_key)

        # --- PyVis 設定 ---
        nt = Network(height="600px", width="100%", bgcolor="#222222", font_color="white", directed=True)
        nt.from_nx(G)
        # 使用力導向圖佈局，讓節點自動散開
        nt.force_atlas_2based(gravity=-50, central_gravity=0.01, spring_length=100, spring_strength=0.08, damping=0.4, overlap=0)
        
        try:
            path = tempfile.mkdtemp()
            full_path = os.path.join(path, "jewel_graph.html")
            nt.save_graph(full_path)
            with open(full_path, 'r', encoding='utf-8') as f:
                return f.read()
        except Exception as e:
            print(f"Graph generation error: {e}")
            return None