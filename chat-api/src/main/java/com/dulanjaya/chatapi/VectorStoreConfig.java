package com.dulanjaya.chatapi;

import org.springframework.ai.embedding.EmbeddingModel;
import org.springframework.ai.vectorstore.SimpleVectorStore;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** Keeps the report pieces in memory. PostgreSQL with pgvector can replace this later. */
@Configuration
public class VectorStoreConfig {

	@Bean
	public SimpleVectorStore vectorStore(EmbeddingModel embeddingModel) {
		return SimpleVectorStore.builder(embeddingModel).build();
	}

}
