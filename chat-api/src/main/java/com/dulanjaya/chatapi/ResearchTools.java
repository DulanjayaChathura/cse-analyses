package com.dulanjaya.chatapi;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;

import org.springframework.ai.document.Document;
import org.springframework.ai.tool.annotation.Tool;
import org.springframework.ai.tool.annotation.ToolParam;

/**
 * The three Java methods Gemini may ask for. It reads the descriptions to choose one; this app runs it.
 * A new object is made for each question, so it can remember what was used for that answer.
 */
class ResearchTools {

	private final CompanyFigures figures;
	private final ReportSearch report;
	final List<String> used = new ArrayList<>();
	final Set<String> notes = new LinkedHashSet<>();   // shown under the answer by this app, not by Gemini
	final Set<Integer> pagesGiven = new TreeSet<>();

	ResearchTools(CompanyFigures figures, ReportSearch report) {
		this.figures = figures;
		this.report = report;
	}

	@Tool(description = "Get one financial figure of one Colombo Stock Exchange company for its last 5 full years, "
			+ "with the source of each. Use it when the question names the companies. Call it once for each company and figure.")
	String getFigure(
			@ToolParam(description = "Share code or company name, for example DIAL or Dialog Axiata") String company,
			@ToolParam(description = "The figure to get") CompanyFigures.Figure figure) {
		used.add("getFigure(" + company + ", " + figure + ")");
		String several = figures.severalMatches(company);
		if (several != null) {
			notes.add(several + ". Ask again with a code if the answer uses the wrong one.");
		}
		return figures.lookUp(company, figure);
	}

	@Tool(description = "Rank all companies by one financial figure in their latest full year. Use it for questions "
			+ "like which company has the highest or lowest figure, or the top 5. Call it once.")
	String rankCompanies(
			@ToolParam(description = "The figure to rank by") CompanyFigures.Figure figure,
			@ToolParam(description = "HIGHEST or LOWEST first") CompanyFigures.Order order,
			@ToolParam(description = "How many companies to return, from 1 to 10. Use 5 if the question doesn't say") int howMany) {
		used.add("rankCompanies(" + figure + ", " + order + ", " + howMany + ")");
		return figures.rank(figure, order, howMany);
	}

	@Tool(description = "Search the 2025/26 annual report of Hemas Holdings PLC (HHL). Use it for questions about "
			+ "HHL's plans, risks, business or reasons, and not for other companies. Returns report text with PDF page numbers.")
	String searchHhlReport(@ToolParam(description = "What to look for, in a few words") String topic) {
		used.add("searchHhlReport(" + topic + ")");
		List<Document> pieces = report.find(topic);
		pagesGiven.addAll(ReportSearch.pages(pieces));
		return pieces.isEmpty() ? "The report is not loaded." : ReportSearch.asText(pieces);
	}

}
