package com.dulanjaya.chatapi;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

import org.springframework.ai.document.Document;
import org.springframework.ai.vectorstore.SearchRequest;
import org.springframework.ai.vectorstore.SimpleVectorStore;
import org.springframework.stereotype.Component;

/** Finds the pieces of the HHL report that are closest to a question. */
@Component
public class ReportSearch {

	private static final int PIECES = 8;
	private static final int PIECES_WITH_NEIGHBOURS = 3;

	/** Every page is about this company, so its name only pulls in pages that happen to print it. */
	private static final Pattern COMPANY = Pattern.compile("\\b(HHL|Hemas( Holdings)?( PLC)?)\\b(['’]s)?",
			Pattern.CASE_INSENSITIVE);

	private final SimpleVectorStore store;

	public ReportSearch(SimpleVectorStore store) {
		this.store = store;
	}

	/**
	 * The 8 closest pieces, plus the pages next to the best 3, because a topic often runs over
	 * several pages. Returned in the order of the report, so the text reads naturally.
	 */
	List<Document> find(String question) {
		String text = COMPANY.matcher(question).replaceAll(" ").strip();
		if (text.isEmpty()) {
			text = question;
		}
		List<Document> best = store.similaritySearch(SearchRequest.builder().query(text).topK(PIECES).build());
		if (best.isEmpty()) {
			return best;
		}
		Set<Integer> pages = new TreeSet<>();
		for (Document piece : best.subList(0, Math.min(PIECES_WITH_NEIGHBOURS, best.size()))) {
			int page = pageNumber(piece);
			pages.addAll(List.of(page - 1, page, page + 1));
		}
		List<Document> neighbours = store.similaritySearch(
				SearchRequest.builder().query(text).topK(40).filterExpression("page IN " + pages).build());
		Map<String, Document> byId = new TreeMap<>();   // no duplicates, sorted by piece number
		best.forEach(d -> byId.put(d.getId(), d));
		neighbours.forEach(d -> byId.put(d.getId(), d));
		return new ArrayList<>(byId.values());
	}

	/** The pieces as text for the model, each with its PDF page number. */
	static String asText(List<Document> pieces) {
		return pieces.stream()
				.map(d -> "[PDF page " + pageNumber(d) + "]\n" + PageNumbers.removePrinted(d.getText()))
				.collect(Collectors.joining("\n\n"));
	}

	static Set<Integer> pages(List<Document> pieces) {
		return pieces.stream().map(ReportSearch::pageNumber).collect(Collectors.toCollection(TreeSet::new));
	}

	static int pageNumber(Document piece) {
		return ((Number) piece.getMetadata().get("page")).intValue();
	}

}
