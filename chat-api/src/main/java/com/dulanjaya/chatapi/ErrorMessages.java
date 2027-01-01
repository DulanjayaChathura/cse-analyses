package com.dulanjaya.chatapi;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

/** Says plainly when Gemini's free limit is used up, instead of showing a blank error 500. */
@RestControllerAdvice(assignableTypes = { AskController.class, ReportController.class, ResearchController.class })
public class ErrorMessages {

	private static final Logger log = LoggerFactory.getLogger(ErrorMessages.class);

	@ExceptionHandler(RuntimeException.class)
	public ResponseEntity<String> failed(RuntimeException e) {
		log.error("Request failed", e);
		for (Throwable t = e; t != null; t = t.getCause()) {
			if (String.valueOf(t.getMessage()).contains("429")) {
				return ResponseEntity.status(429)
						.body("Gemini's free limit is used up. Wait a minute. If it still fails, the daily limit is reached.");
			}
		}
		return ResponseEntity.status(500).body("Something went wrong. See the IntelliJ console for the reason.");
	}

}
