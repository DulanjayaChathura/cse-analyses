package com.dulanjaya.chatapi;

import java.io.File;
import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import java.util.stream.Collectors;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

/**
 * Reads the figures in research/CODE/record.json. All the exact work is here, not in the model:
 * finding the company, choosing the years, and changing Rs mn and Rs '000 to Rs bn.
 */
@Component
public class CompanyFigures {

	private static final int YEARS = 5;

	private static final int MOST_IN_RANKING = 10;

	/** The figures Gemini can ask for: the name used in record.json, and the unit it is ranked in. */
	public enum Figure {
		REVENUE("revenue", "Rs bn"), OPERATING_PROFIT("operatingProfit", "Rs bn"),
		PROFIT_BEFORE_TAX("profitBeforeTax", "Rs bn"), NET_PROFIT("netProfit", "Rs bn"),
		NET_PROFIT_OF_OWNERS("netProfitOwners", "Rs bn"), EARNINGS_PER_SHARE("eps", "Rs"),
		DIVIDEND_PER_SHARE("dividendPerShare", "Rs"), NET_ASSETS_PER_SHARE("navPerShare", "Rs"),
		TOTAL_EQUITY("totalEquity", "Rs bn"), TOTAL_ASSETS("totalAssets", "Rs bn"),
		BORROWINGS("borrowings", "Rs bn"), CASH("cash", "Rs bn"),
		OPERATING_CASH_FLOW("operatingCashFlow", "Rs bn"), RETURN_ON_EQUITY("roe", "%");

		private final String key;
		private final String unit;

		Figure(String key, String unit) {
			this.key = key;
			this.unit = unit;
		}
	}

	public enum Order {
		HIGHEST, LOWEST
	}

	/** One company's place in a ranking. */
	private record Ranked(String code, String yearEnd, Amount amount) {
	}

	// The parts of the JSON files this app needs. Everything else in them is ignored.
	@JsonIgnoreProperties(ignoreUnknown = true)
	record CompanyFile(Company company) {
	}

	@JsonIgnoreProperties(ignoreUnknown = true)
	record Company(String name) {
	}

	@JsonIgnoreProperties(ignoreUnknown = true)
	record ResearchRecord(List<Period> periods) {
	}

	@JsonIgnoreProperties(ignoreUnknown = true)
	record Period(String periodEnd, String type, Map<String, Amount> figures) {
	}

	@JsonIgnoreProperties(ignoreUnknown = true)
	record Amount(BigDecimal value, String unit, String source, String note) {

		/** Records mix units, so rupee amounts are all changed to Rs bn. Per-share, % and USD stay as they are. */
		Amount inBillions() {
			int places = switch (unit) {
				case "Rs mn" -> 3;
				case "Rs '000" -> 6;
				default -> 0;
			};
			return new Amount(value.movePointLeft(places), places == 0 ? unit : "Rs bn", source, note);
		}

		/** The page numbers in a source are the research file's own, so they are labelled as that. */
		String asText() {
			return value.stripTrailingZeros().toPlainString() + " " + unit
					+ " | research file source: " + (source == null ? "not recorded" : source)
					+ (note == null ? "" : " | note: " + note);
		}
	}

	private final JsonMapper json = new JsonMapper();
	private final File research;
	private final Map<String, String> names = new TreeMap<>();   // HHL.N0000 -> Hemas Holdings PLC

	public CompanyFigures(@Value("${research.project-folder}") File project) {
		this.research = new File(project, "research");
		File[] folders = research.listFiles(File::isDirectory);
		if (folders == null) {
			throw new IllegalStateException("No research folder at " + research.getAbsolutePath()
					+ ". Check research.project-folder in application.properties.");
		}
		for (File folder : folders) {
			File details = new File(project, "data/" + folder.getName() + ".json");
			if (new File(folder, "record.json").exists() && details.exists()) {
				names.put(folder.getName(), json.readValue(details, CompanyFile.class).company().name());
			}
		}
	}

	/** One figure for the last 5 full years, as text for the model. Problems are text too, so it can react. */
	public String lookUp(String company, Figure figure) {
		List<String> codes = match(company);
		if (codes.isEmpty()) {
			return "No research record for '" + company + "'.";
		}
		if (codes.size() > 1) {
			return matches(company, codes) + ". Use one of these codes.";
		}
		String code = codes.get(0);
		List<Period> years = fullYears(code);
		StringBuilder text = new StringBuilder(names.get(code) + " (" + code + "), " + figure + ":");
		for (Period year : years.subList(0, Math.min(YEARS, years.size()))) {
			Amount amount = year.figures().get(figure.key);
			text.append("\n- year ended ").append(year.periodEnd()).append(": ")
					.append(amount == null || amount.value() == null ? "not in the research record"
							: amount.inBillions().asText());
		}
		return text.toString();
	}

	/** The companies with the highest or lowest figure in their latest full year. Java sorts, not the model. */
	public String rank(Figure figure, Order order, int howMany) {
		List<Ranked> ranked = new ArrayList<>();
		for (String code : names.keySet()) {
			List<Period> years = fullYears(code);
			Amount amount = years.isEmpty() ? null : years.get(0).figures().get(figure.key);
			if (amount == null || amount.value() == null || !amount.inBillions().unit().equals(figure.unit)) {
				continue;   // not recorded, or in US dollars, which can't be compared with rupees
			}
			ranked.add(new Ranked(code, years.get(0).periodEnd(), amount.inBillions()));
		}
		Comparator<Ranked> bySize = Comparator.comparing(r -> r.amount().value());
		ranked.sort(order == Order.HIGHEST ? bySize.reversed() : bySize);

		StringBuilder text = new StringBuilder(order + " " + figure + " in the latest full year. Compared "
				+ ranked.size() + " of the " + names.size() + " companies with a research record. The other "
				+ (names.size() - ranked.size()) + " have no figure that can be compared.");
		if (figure == Figure.RETURN_ON_EQUITY) {
			text.append(" Most are the companies' own ratios, and companies can calculate them in different ways.");
		}
		int shown = Math.min(Math.max(1, Math.min(howMany, MOST_IN_RANKING)), ranked.size());
		for (int i = 0; i < shown; i++) {
			Ranked r = ranked.get(i);
			text.append("\n").append(i + 1).append(". ").append(names.get(r.code())).append(" (").append(r.code())
					.append("), year ended ").append(r.yearEnd()).append(": ").append(r.amount().asText());
		}
		return text.toString();
	}

	/** A sentence for the reader when a name fits several companies, or null when it doesn't. */
	public String severalMatches(String company) {
		List<String> codes = match(company);
		return codes.size() > 1 ? matches(company, codes) : null;
	}

	private String matches(String company, List<String> codes) {
		return "More than one company matches '" + company + "': "
				+ codes.stream().map(c -> names.get(c) + " (" + c + ")").collect(Collectors.joining(", "));
	}

	private List<Period> fullYears(String code) {
		List<Period> years = new ArrayList<>(
				json.readValue(new File(research, code + "/record.json"), ResearchRecord.class).periods());
		years.removeIf(p -> !"annual".equals(p.type()));
		years.sort(Comparator.comparing(Period::periodEnd).reversed());   // newest first
		return years;
	}

	/** Exact code first, then exact name, then part of a name. */
	List<String> match(String company) {
		String wanted = simple(company);
		if (wanted.isEmpty()) {
			return List.of();
		}
		List<String> exact = names.keySet().stream()
				.filter(c -> simple(c).equals(wanted) || simple(c.split("\\.")[0]).equals(wanted)).toList();
		if (exact.isEmpty()) {
			exact = names.keySet().stream().filter(c -> simple(names.get(c)).equals(wanted)).toList();
		}
		return !exact.isEmpty() ? exact
				: names.keySet().stream().filter(c -> (" " + simple(names.get(c)) + " ").contains(" " + wanted + " "))
						.toList();
	}

	private static String simple(String text) {
		return text.toLowerCase(Locale.ROOT).replaceAll("\\bplc\\b", " ").replaceAll("[^a-z0-9]+", " ").strip();
	}

}
