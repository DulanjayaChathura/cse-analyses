package com.dulanjaya.chatapi;

import org.springframework.ai.chat.client.ChatClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** Sends a question to Gemini and returns its answer. No report text yet: this is the "without RAG" version. */
@RestController
public class AskController {

	private final ChatClient chatClient;

	public AskController(ChatClient.Builder builder) {
		this.chatClient = builder.build();
	}

	@GetMapping(value = "/ask", produces = "text/plain;charset=UTF-8")
	public String ask(@RequestParam("question") String question) {
		return chatClient.prompt()
				.user(question)
				.call()
				.content();
	}

}
