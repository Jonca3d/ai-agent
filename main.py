
# from typing import TypedDict, Annotated, List

# from langgraph.graph import StateGraph, END, START
# from langgraph.graph.message import add_messages

# from langchain_openai import ChatOpenAI
# from langchain_core.tools import tool
# from langchain_core.messages import ToolMessage, AIMessage, HumanMessage

# from pydantic import BaseModel
# import os
# from dotenv import load_dotenv
# from datetime import datetime
# import math

# load_dotenv()

# class AgentState(TypedDict):
#     messages: Annotated[List[str], add_messages]
#     current_step: str
#     data: dict

# print(f"OPENROUTER_API_KEY: {os.getenv("OPENROUTER_API_KEY")}")

# llm = ChatOpenAI(
#     base_url="https://openrouter.ai/api/v1",
#     api_key=os.getenv("OPENROUTER_API_KEY"),
#     model="poolside/laguna-m.1:free"
# )

# @tool
# def get_weather(city: str) -> str:
#     """Получить текущую погоду в городе"""
#     # Имитация API погоды
#     weather_data = {
#         "Москва": "☀️ +22°C, солнечно",
#         "Санкт-Петербург": "☁️ +18°C, облачно",
#         "Новосибирск": "🌧️ +12°C, дождь",
#     }
#     return weather_data.get(city, f"🌡️ Данных о погоде в {city} нет")

# @tool
# def get_current_time() -> str:
#     """Получить текущую дату и время"""
#     now = datetime.now()
#     return now.strftime("%d.%m.%Y %H:%M:%S")

# @tool
# def search_knowledge(query: str) -> str:
#     """Поиск в базе знаний (симулированный)"""
#     knowledge_base = {
#         "langgraph": "LangGraph - библиотека для создания графовых LLM приложений с циклами и ветвлениями",
#         "python": "Python - высокоуровневый язык программирования, созданный Гвидо ван Россумом",
#         "ai": "ИИ (искусственный интеллект) - область компьютерных наук, занимающаяся созданием умных машин"
#     }
    
#     for key, value in knowledge_base.items():
#         if query.lower() in key.lower():
#             return f"🔍 Найдено: {value}"
#     return f"❌ Информация по '{query}' не найдена"

# tools = [get_weather, get_current_time, search_knowledge]

# llm_with_tools = llm.bind_tools(tools)

# def get_input_node(state: AgentState) -> AgentState:
#     """Узел для получения пользовательского ввода"""
#     user_input = input("Введите ваш запрос: ")

#     return {
#         "messages": [f"Пользователь: {user_input}"],
#         "current_step": "processing",
#         "data": {"user_query": user_input}
#     }


# def process_node(state: AgentState) -> AgentState:
#     """Узел обработки запроса через LLM"""
#     query = state["data"]["user_query"]

#     response = llm.invoke(query)

#     return {
#         "messages": [f"Ассистент: {response.content}"],
#         "current_step": "completed",
#         "data": {**state["data"], "llm_response": response.content}
#     }