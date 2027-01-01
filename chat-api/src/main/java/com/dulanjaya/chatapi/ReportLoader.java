package com.dulanjaya.chatapi;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.ai.document.Document;
import org.springframework.ai.reader.pdf.PagePdfDocumentReader;
import org.springframework.ai.transformer.splitter.TokenTextSplitter;
import org.springframework.ai.vectorstore.SimpleVectorStore;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.FileSystemResource;
import org.springframework.stereotype.Service;

/**
 * Prepares the report for searching: read the PDF, cut it into pieces, turn each piece into
 * numbers (an embedding) and save them. This is done once; later starts use the saved file.
 *
 * It works slowly on purpose, because the free tier allows 100 requests and 30,000 tokens a
 * minute. Progress is saved after every group, so a stopped load continues where it ended.
 */
@Service
public class ReportLoader {

	private static final Logger log = LoggerFactory.getLogger(ReportLoader.class);

	private static final int MAX_PIECES_PER_MINUTE = 60;
	private static final int MAX_TOKENS_PER_MINUTE = 20_000;
	private static final int MAX_TRIES = 3;

	private final SimpleVectorStore store;
	private final Path report;
	private final Path storeFile;
	private final Path progressFile;
	private final AtomicBoolean running = new AtomicBoolean();

	private volatile String status = "Not loaded yet. Open /load to start.";

	public ReportLoader(SimpleVectorStore store, @Value("${report.file}") String report,
			@Value("${report.data-folder}") String dataFolder) throws IOException {
		this.store = store;
		this.report = Path.of(report);
		this.storeFile = Path.of(dataFolder, "report-pieces.json");
		this.progressFile = Path.of(dataFolder, "pieces-done.txt");
		if (Files.exists(storeFile)) {
			store.load(storeFile.toFile());
			status = piecesDone() + " pieces are ready from an earlier load.";
			log.info(status);
		}
	}

	public String status() {
		return status;
	}

	/** Starts loading in the background and returns at once. */
	public String start() {
		if (!Files.exists(report)) {
			return "The report wasn't found: " + report + ". Correct report.file in application.properties.";
		}
		if (!running.compareAndSet(false, true)) {
			return "Already loading. " + status;
		}
		Thread thread = new Thread(this::load, "report-loader");
		thread.setDaemon(true);
		thread.start();
		return "Loading started. Open /status to follow it.";
	}

	private void load() {
		try {
			update("Reading the PDF...");
			List<Document> pieces = readPieces();
			int done = piecesDone();
			while (done < pieces.size()) {
				List<Document> group = nextGroup(pieces, done);
				addWithRetry(group);
				done += group.size();
				save(done);
				update("Loaded " + done + " of " + pieces.size() + " pieces.");
				if (done < pieces.size()) {
					Thread.sleep(61_000);
				}
			}
			update("Finished: " + done + " pieces are ready. Ask a question at /ask-report.");
		}
		catch (InterruptedException e) {
			Thread.currentThread().interrupt();
		}
		catch (Exception e) {
			log.error("Loading stopped", e);
			update("Stopped: " + e.getMessage() + " Finished pieces are saved. Open /load to continue.");
		}
		finally {
			running.set(false);
		}
	}

	/** One or more pieces for each page. A piece never crosses pages, so its page number is exact. */
	private List<Document> readPieces() {
		TokenTextSplitter splitter = TokenTextSplitter.builder().withChunkSize(1000).withChunkOverlap(100).build();
		List<Document> pieces = new ArrayList<>();
		for (Document page : new PagePdfDocumentReader(new FileSystemResource(report)).read()) {
			if (page.getText() == null || page.getText().isBlank()) {
				continue;
			}
			Object number = page.getMetadata().get(PagePdfDocumentReader.METADATA_START_PAGE_NUMBER);
			if (number == null) {
				throw new IllegalStateException("The PDF reader gave no page number.");
			}
			// Tables come out with long runs of spaces. Keep the gap, but not hundreds of spaces.
			String text = page.getText().replaceAll("[ \\t]{4,}", "    ").strip();
			for (Document part : splitter.apply(List.of(new Document(text)))) {
				String id = String.format("piece-%05d", pieces.size());
				pieces.add(new Document(id, part.getText(), Map.of("page", number)));
			}
		}
		return pieces;
	}

	/** The next pieces that fit in one minute of the free tier. */
	private static List<Document> nextGroup(List<Document> pieces, int from) {
		List<Document> group = new ArrayList<>();
		int tokens = 0;
		for (int i = from; i < pieces.size() && group.size() < MAX_PIECES_PER_MINUTE; i++) {
			int size = roughTokens(pieces.get(i).getText());
			if (!group.isEmpty() && tokens + size > MAX_TOKENS_PER_MINUTE) {
				break;
			}
			tokens += size;
			group.add(pieces.get(i));
		}
		return group;
	}

	/** A careful guess: each digit can be a token, and other text is about 3 characters a token. */
	private static int roughTokens(String text) {
		int digits = (int) text.chars().filter(Character::isDigit).count();
		return digits + (text.length() - digits) / 3;
	}

	private void addWithRetry(List<Document> group) throws InterruptedException {
		for (int attempt = 1;; attempt++) {
			try {
				store.add(group);
				return;
			}
			catch (RuntimeException e) {
				if (attempt == MAX_TRIES) {
					throw e;
				}
				log.warn("Group failed (try {} of {}), waiting a minute: {}", attempt, MAX_TRIES, e.getMessage());
				Thread.sleep(65_000);
			}
		}
	}

	private int piecesDone() throws IOException {
		return Files.exists(progressFile) ? Integer.parseInt(Files.readString(progressFile).strip()) : 0;
	}

	private void save(int done) throws IOException {
		Files.createDirectories(storeFile.toAbsolutePath().getParent());
		store.save(storeFile.toFile());
		Files.writeString(progressFile, String.valueOf(done));
	}

	private void update(String text) {
		status = text;
		log.info(text);
	}

}
