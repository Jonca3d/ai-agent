import { useCallback, useEffect, useRef, useState } from "react";

function wsUrl() {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.host}/ws`;
}

let messageCounterSeed = 0;
function nextId() {
  messageCounterSeed += 1;
  return `${Date.now()}-${messageCounterSeed}`;
}

// Manages the agent WebSocket connection and derived chat/timeline/HITL state.
export function useAgentSocket({ onFinal } = {}) {
  const [connected, setConnected] = useState(false);
  const [threadId, setThreadId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [stages, setStages] = useState([]); // [{ node, ts }]
  const [hitl, setHitl] = useState(null); // { message, hitl_session_id }
  const [processing, setProcessing] = useState(false);

  const socketRef = useRef(null);
  const reconnectRef = useRef(null);
  const onFinalRef = useRef(onFinal);
  onFinalRef.current = onFinal;

  const pushMessage = useCallback((message) => {
    setMessages((prev) => [...prev, { id: nextId(), ts: Date.now(), ...message }]);
  }, []);

  const connect = useCallback(() => {
    const socket = new WebSocket(wsUrl());
    socketRef.current = socket;

    socket.onopen = () => setConnected(true);
    socket.onclose = () => {
      setConnected(false);
      reconnectRef.current = setTimeout(connect, 1500);
    };
    socket.onerror = () => socket.close();

    socket.onmessage = (event) => {
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }

      switch (data.event) {
        case "ready":
        case "session_reset":
          setThreadId(data.thread_id);
          break;
        case "accepted":
          setProcessing(true);
          setStages([]);
          break;
        case "stage":
          setStages((prev) => [...prev, { node: data.stage?.node, ts: Date.now() }]);
          break;
        case "hitl":
          setHitl({ message: data.message, hitl_session_id: data.hitl_session_id });
          setProcessing(false);
          pushMessage({ role: "agent", kind: "hitl", text: data.message });
          break;
        case "final":
          setHitl(null);
          setProcessing(false);
          pushMessage({ role: "agent", kind: "final", text: data.message, receiptId: data.receipt_id });
          if (onFinalRef.current) onFinalRef.current(data.receipt_id);
          break;
        case "debug":
          break;
        case "error":
          setProcessing(false);
          pushMessage({ role: "system", kind: "error", text: data.message });
          break;
        default:
          break;
      }
    };
  }, [pushMessage]);

  useEffect(() => {
    connect();
    return () => {
      if (reconnectRef.current) clearTimeout(reconnectRef.current);
      if (socketRef.current) {
        socketRef.current.onclose = null;
        socketRef.current.close();
      }
    };
  }, [connect]);

  const sendRaw = useCallback((payload) => {
    const socket = socketRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) return false;
    socket.send(JSON.stringify(payload));
    return true;
  }, []);

  const sendText = useCallback(
    (text) => {
      const value = (text || "").trim();
      if (!value) return;
      pushMessage({ role: "user", kind: "text", text: value });
      sendRaw({ type: "text", text: value });
    },
    [pushMessage, sendRaw]
  );

  const sendImage = useCallback(
    ({ dataBase64, mimeType, filename, comment }) => {
      pushMessage({ role: "user", kind: "image", text: comment || "Изображение чека", filename });
      sendRaw({
        type: "image",
        data_base64: dataBase64,
        mime_type: mimeType,
        filename,
        comment: comment || "",
      });
    },
    [pushMessage, sendRaw]
  );

  const sendAudio = useCallback(
    ({ dataBase64, mimeType, filename, comment }) => {
      pushMessage({ role: "user", kind: "audio", text: comment || "Голосовое сообщение", filename });
      sendRaw({
        type: "audio",
        data_base64: dataBase64,
        mime_type: mimeType,
        filename,
        comment: comment || "",
      });
    },
    [pushMessage, sendRaw]
  );

  const sendEmail = useCallback(
    (html) => {
      pushMessage({ role: "user", kind: "email", text: "Электронный чек (HTML)" });
      sendRaw({ type: "email", html });
    },
    [pushMessage, sendRaw]
  );

  const sendHitlAnswer = useCallback(
    (answer) => {
      const value = (answer || "").trim();
      if (!value || !hitl) return;
      pushMessage({ role: "user", kind: "text", text: value });
      sendRaw({ type: "text", text: value, hitl_session_id: hitl.hitl_session_id });
      setHitl(null);
    },
    [hitl, pushMessage, sendRaw]
  );

  return {
    connected,
    threadId,
    messages,
    stages,
    hitl,
    processing,
    sendText,
    sendImage,
    sendAudio,
    sendEmail,
    sendHitlAnswer,
  };
}
