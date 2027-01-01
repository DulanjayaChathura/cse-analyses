package com.dulanjaya.chatapi;

import java.util.Collection;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Keeps the page numbers in answers right. Each page has two numbers: its place in the PDF, and the
 * one printed at the bottom (2 lower in this report). The model mixed them up, so the printed one is
 * removed from the text it gets, and every page it cites is checked against the pages it was given.
 */
final class PageNumbers {

	private static final Pattern LEFT_FOOTER = Pattern
			.compile("\\b\\d{1,3}\\s+Hemas\\s+Holdings\\s+PLC\\s+\\|\\s+Annual\\s+Report\\s+2025/26");
	private static final Pattern RIGHT_FOOTER = Pattern
			.compile("Enriching\\s+Lives\\s+Through\\s+Purposeful\\s+Progress\\s+\\d{1,3}");

	/** One page or a range: "79", "79-81", "79 to 81". */
	private static final String PAGES = "\\d{1,3}\\b(?:\\s*(?:[-–—]|to)\\s*\\d{1,3}\\b)?";

	/** "PDF page 12", "PDF pages 10 and 11", "PDF pages 79–81, 116". */
	private static final Pattern CITED = Pattern.compile(
			"PDF pages?\\s+(" + PAGES + "(?:\\s*(?:,\\s*and|,|and|&)\\s*" + PAGES + ")*)", Pattern.CASE_INSENSITIVE);
	private static final Pattern RANGE = Pattern.compile("(\\d+)(?:\\s*(?:[-–—]|to)\\s*(\\d+))?");

	private PageNumbers() {
	}

	static String removePrinted(String text) {
		return RIGHT_FOOTER.matcher(LEFT_FOOTER.matcher(text).replaceAll(" ")).replaceAll(" ");
	}

	/** Pages the answer cites that the model never received, so they can't be right. */
	static Set<Integer> notGiven(String answer, Collection<Integer> given) {
		Set<Integer> cited = new TreeSet<>();
		Matcher list = CITED.matcher(answer);
		while (list.find()) {
			Matcher range = RANGE.matcher(list.group(1));
			while (range.find()) {
				int first = Integer.parseInt(range.group(1));
				int last = range.group(2) == null ? first : Integer.parseInt(range.group(2));
				cited.add(first);
				for (int page = first; page <= last; page++) {
					cited.add(page);
				}
				cited.add(last);
			}
		}
		cited.removeAll(given);
		return cited;
	}

}
