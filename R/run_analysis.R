#!/usr/bin/env Rscript

APP_TITLE <- "GridScope Studio"

get_project_root <- function() {
  args <- commandArgs(trailingOnly = FALSE)
  file_arg <- grep("^--file=", args, value = TRUE)

  if (length(file_arg) == 0) {
    return(normalizePath(getwd(), mustWork = TRUE))
  }

  script_path <- normalizePath(sub("^--file=", "", file_arg[[1]]), mustWork = TRUE)
  normalizePath(file.path(dirname(script_path), ".."), mustWork = TRUE)
}

parse_cli_args <- function() {
  args <- commandArgs(trailingOnly = TRUE)
  options <- list(input = NULL, output = NULL)

  if ("--help" %in% args || "-h" %in% args) {
    cat(
      "Usage:\n",
      "  Rscript R/run_analysis.R\n",
      "  Rscript R/run_analysis.R --input path/to/energy.csv --output output/custom-report.html\n\n",
      "Custom CSV columns:\n",
      "  day or date\n",
      "  grid_import_kwh or total_kwh, or peak_kwh/shoulder_kwh/offpeak_kwh\n",
      "  optional: household_id, neighbourhood, solar_export_kwh, estimated_bill\n\n",
      "Outputs:\n",
      "  output/tables/user_input_audit.csv records dropped rows, inferred fields, and value guardrails.\n",
      sep = ""
    )
    quit(save = "no", status = 0)
  }

  i <- 1
  while (i <= length(args)) {
    if (args[[i]] == "--input") {
      if (i == length(args)) {
        stop("--input requires a path.", call. = FALSE)
      }
      options$input <- args[[i + 1]]
      i <- i + 2
    } else if (args[[i]] == "--output") {
      if (i == length(args)) {
        stop("--output requires a path.", call. = FALSE)
      }
      options$output <- args[[i + 1]]
      i <- i + 2
    } else {
      stop(paste("Unknown argument:", args[[i]]), call. = FALSE)
    }
  }

  options
}

run_checked <- function(command, args, stdin = NULL) {
  output <- system2(
    command = command,
    args = args,
    stdin = stdin,
    stdout = TRUE,
    stderr = TRUE
  )
  status <- attr(output, "status")

  if (!is.null(status) && status != 0) {
    stop(paste(output, collapse = "\n"), call. = FALSE)
  }

  output
}

execute_sql_file <- function(sqlite, db_path, sql_file) {
  message("Running SQL: ", basename(sql_file))
  invisible(run_checked(sqlite, db_path, stdin = sql_file))
}

query_to_frame <- function(sqlite, db_path, sql_file) {
  output <- run_checked(
    sqlite,
    c("-header", "-csv", db_path),
    stdin = sql_file
  )

  if (length(output) == 0) {
    return(data.frame())
  }

  read.csv(
    text = paste(output, collapse = "\n"),
    stringsAsFactors = FALSE,
    check.names = FALSE
  )
}

sqlite_import_path <- function(path) {
  paste0('"', gsub('"', '""', normalizePath(path, mustWork = TRUE), fixed = TRUE), '"')
}

import_csv_to_table <- function(sqlite, db_path, csv_path, table_name) {
  import_script <- tempfile(fileext = ".sql")
  writeLines(
    c(
      ".mode csv",
      paste(".import --skip 1", sqlite_import_path(csv_path), table_name)
    ),
    import_script
  )
  invisible(run_checked(sqlite, db_path, stdin = import_script))
}

normalise_column_name <- function(value) {
  value <- tolower(trimws(value))
  value <- gsub("[^a-z0-9]+", "_", value)
  gsub("^_|_$", "", value)
}

find_column <- function(headers, candidates) {
  match_index <- match(candidates, headers)
  match_index <- match_index[!is.na(match_index)]

  if (length(match_index) == 0) {
    return(NA_integer_)
  }

  match_index[[1]]
}

parse_user_dates <- function(values) {
  values <- trimws(as.character(values))
  parsed <- rep(as.Date(NA), length(values))
  formats <- c("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y", "%Y/%m/%d")

  for (format in formats) {
    candidates <- suppressWarnings(as.Date(values, format = format))
    parsed[is.na(parsed) & !is.na(candidates)] <- candidates[is.na(parsed) & !is.na(candidates)]
  }

  parsed
}

numeric_values <- function(values, default = 0) {
  cleaned <- gsub("[$,[:space:]]", "", as.character(values))
  cleaned[cleaned == ""] <- NA_character_
  parsed <- suppressWarnings(as.numeric(cleaned))
  parsed[is.na(parsed)] <- default
  parsed
}

optional_numeric_values <- function(values) {
  cleaned <- gsub("[$,[:space:]]", "", as.character(values))
  cleaned[cleaned == ""] <- NA_character_
  suppressWarnings(as.numeric(cleaned))
}

column_or_default <- function(data, column, default) {
  if (is.na(column)) {
    if (length(default) == nrow(data)) {
      return(default)
    }

    return(rep(default, nrow(data)))
  }

  data[[column]]
}

build_user_audit <- function(
  raw_rows,
  retained_rows,
  dropped_date_rows,
  has_tiered_usage,
  negative_energy_values,
  negative_bill_values,
  bill,
  household,
  dates
) {
  date_range_days <- if (length(dates) == 0) {
    0L
  } else {
    as.integer(max(dates) - min(dates)) + 1L
  }
  bill_rows <- sum(!is.na(bill))
  missing_bill_rows <- retained_rows - bill_rows
  duplicate_day_households <- sum(duplicated(paste(dates, household, sep = "::")))
  usage_mode <- if (has_tiered_usage) {
    "Tiered kWh columns supplied"
  } else {
    "Total/grid kWh split into peak, shoulder, and off-peak"
  }

  data.frame(
    check = c(
      "Rows loaded",
      "Rows retained",
      "Rows dropped for invalid dates",
      "Usage mode",
      "Date coverage",
      "Households",
      "Bill coverage",
      "Duplicate day-household rows",
      "Negative energy values clipped",
      "Negative bill values ignored"
    ),
    value = c(
      raw_rows,
      retained_rows,
      dropped_date_rows,
      usage_mode,
      paste(date_range_days, "days"),
      length(unique(household)),
      paste0(bill_rows, "/", retained_rows, " rows"),
      duplicate_day_households,
      negative_energy_values,
      negative_bill_values
    ),
    status = c(
      "info",
      ifelse(retained_rows == raw_rows, "ok", "review"),
      ifelse(dropped_date_rows == 0, "ok", "review"),
      ifelse(has_tiered_usage, "ok", "inferred"),
      "info",
      "info",
      ifelse(missing_bill_rows == 0, "ok", "partial"),
      ifelse(duplicate_day_households == 0, "ok", "review"),
      ifelse(negative_energy_values == 0, "ok", "clipped"),
      ifelse(negative_bill_values == 0, "ok", "ignored")
    ),
    detail = c(
      "Input rows found after the header.",
      "Rows used in the analysis after date parsing.",
      "Rows without a parseable date are excluded.",
      "Explains whether the analysis used supplied time-of-use tiers or estimated them from totals.",
      "Inclusive first-to-last date span for retained rows.",
      "Distinct household or account identifiers after blank values become Unknown.",
      "Rows with usable estimated_bill values.",
      "Repeated readings for the same household and date; keep them only when they are intentional sub-meter rows.",
      "Energy values below zero are set to zero before import.",
      "Negative bills are treated as missing values."
    ),
    stringsAsFactors = FALSE
  )
}

normalise_user_csv <- function(input_path) {
  raw <- read.csv(
    input_path,
    stringsAsFactors = FALSE,
    check.names = FALSE
  )

  if (nrow(raw) == 0) {
    stop("The input CSV has no data rows.", call. = FALSE)
  }

  raw_rows <- nrow(raw)
  headers <- normalise_column_name(names(raw))
  columns <- list(
    day = find_column(headers, c("day", "date", "reading_date", "timestamp", "meter_date")),
    household = find_column(headers, c("household_id", "account_id", "site_id", "meter_id", "customer_id")),
    neighbourhood = find_column(headers, c("neighbourhood", "neighborhood", "suburb", "area", "region")),
    peak = find_column(headers, c("peak_kwh", "peak", "peak_usage_kwh")),
    shoulder = find_column(headers, c("shoulder_kwh", "shoulder", "shoulder_usage_kwh")),
    offpeak = find_column(headers, c("offpeak_kwh", "off_peak_kwh", "offpeak", "off_peak")),
    solar = find_column(headers, c("solar_export_kwh", "solar_kwh", "export_kwh", "solar_export")),
    grid = find_column(headers, c("grid_import_kwh", "import_kwh", "grid_kwh", "usage_kwh", "consumption_kwh")),
    total = find_column(headers, c("total_kwh", "consumed_kwh", "energy_kwh", "kwh")),
    bill = find_column(headers, c("estimated_bill", "bill", "cost", "amount", "charge"))
  )

  if (is.na(columns$day)) {
    stop("The input CSV needs a date column named day, date, reading_date, or timestamp.", call. = FALSE)
  }

  has_tiered_usage <- !is.na(columns$peak) || !is.na(columns$shoulder) || !is.na(columns$offpeak)
  has_total_usage <- !is.na(columns$grid) || !is.na(columns$total)
  if (!has_tiered_usage && !has_total_usage) {
    stop("The input CSV needs grid_import_kwh, total_kwh, or peak/shoulder/offpeak kWh columns.", call. = FALSE)
  }

  dates <- parse_user_dates(raw[[columns$day]])
  valid_rows <- !is.na(dates)
  dropped_date_rows <- sum(!valid_rows)
  if (!any(valid_rows)) {
    stop("No valid dates were found in the input CSV.", call. = FALSE)
  }

  raw <- raw[valid_rows, , drop = FALSE]
  dates <- dates[valid_rows]

  supplied_total <- numeric_values(column_or_default(raw, columns$total, column_or_default(raw, columns$grid, 0)))
  peak <- numeric_values(column_or_default(raw, columns$peak, 0))
  shoulder <- numeric_values(column_or_default(raw, columns$shoulder, 0))
  offpeak <- numeric_values(column_or_default(raw, columns$offpeak, 0))

  if (!has_tiered_usage) {
    peak <- supplied_total * 0.44
    shoulder <- supplied_total * 0.34
    offpeak <- supplied_total * 0.22
  }

  solar <- numeric_values(column_or_default(raw, columns$solar, 0))
  grid <- if (is.na(columns$grid)) {
    pmax(0, peak + shoulder + offpeak - solar)
  } else {
    numeric_values(raw[[columns$grid]])
  }

  bill <- if (is.na(columns$bill)) {
    rep(NA_real_, nrow(raw))
  } else {
    optional_numeric_values(raw[[columns$bill]])
  }

  household <- as.character(column_or_default(raw, columns$household, "Unknown"))
  neighbourhood <- as.character(column_or_default(raw, columns$neighbourhood, "Ungrouped"))
  household[trimws(household) == ""] <- "Unknown"
  neighbourhood[trimws(neighbourhood) == ""] <- "Ungrouped"

  negative_energy_values <- sum(c(peak, shoulder, offpeak, solar, grid) < 0, na.rm = TRUE)
  negative_bill_values <- sum(!is.na(bill) & bill < 0)
  peak <- pmax(0, peak)
  shoulder <- pmax(0, shoulder)
  offpeak <- pmax(0, offpeak)
  solar <- pmax(0, solar)
  grid <- pmax(0, grid)
  bill[!is.na(bill) & bill < 0] <- NA_real_

  normalised <- data.frame(
    day = format(dates, "%Y-%m-%d"),
    household_id = household,
    neighbourhood = neighbourhood,
    peak_kwh = round(peak, 4),
    shoulder_kwh = round(shoulder, 4),
    offpeak_kwh = round(offpeak, 4),
    solar_export_kwh = round(solar, 4),
    grid_import_kwh = round(grid, 4),
    estimated_bill = round(bill, 4),
    stringsAsFactors = FALSE
  )

  attr(normalised, "audit") <- build_user_audit(
    raw_rows = raw_rows,
    retained_rows = nrow(normalised),
    dropped_date_rows = dropped_date_rows,
    has_tiered_usage = has_tiered_usage,
    negative_energy_values = negative_energy_values,
    negative_bill_values = negative_bill_values,
    bill = bill,
    household = household,
    dates = dates
  )

  normalised
}

write_table <- function(data, path) {
  write.csv(data, path, row.names = FALSE)
  message("Wrote table: ", path)
}

copy_report_assets <- function(root, output_dir) {
  asset_dir <- file.path(output_dir, "assets")
  dir.create(asset_dir, recursive = TRUE, showWarnings = FALSE)

  for (asset in c("studio.css", "studio.js")) {
    source <- file.path(root, "assets", asset)
    target <- file.path(asset_dir, asset)
    if (file.exists(source)) {
      file.copy(source, target, overwrite = TRUE)
      message("Copied asset: ", target)
    }
  }
}

publish_index <- function(report_path) {
  index_path <- file.path(dirname(report_path), "index.html")
  file.copy(report_path, index_path, overwrite = TRUE)
  message("Published index: ", index_path)
}

money <- function(x) {
  paste0("$", format(round(x, 2), big.mark = ",", nsmall = 2, trim = TRUE))
}

number <- function(x, digits = 1) {
  format(round(x, digits), big.mark = ",", nsmall = digits, trim = TRUE)
}

percent <- function(x, digits = 1) {
  paste0(number(x, digits), "%")
}

html_escape <- function(x) {
  x <- gsub("&", "&amp;", x, fixed = TRUE)
  x <- gsub("<", "&lt;", x, fixed = TRUE)
  x <- gsub(">", "&gt;", x, fixed = TRUE)
  x <- gsub('"', "&quot;", x, fixed = TRUE)
  x
}

data_frame_to_html <- function(data, limit = 8) {
  data <- head(data, limit)

  if (nrow(data) == 0) {
    return("<p class=\"empty-note\">No rows to display.</p>")
  }

  header <- paste0("<th>", html_escape(names(data)), "</th>", collapse = "")
  rows <- apply(data, 1, function(row) {
    paste0("<tr>", paste0("<td>", html_escape(as.character(row)), "</td>", collapse = ""), "</tr>")
  })

  paste0(
    "<table><thead><tr>", header, "</tr></thead><tbody>",
    paste(rows, collapse = "\n"),
    "</tbody></table>"
  )
}

action_row <- function(priority, signal, recommendation, impact) {
  data.frame(
    priority = priority,
    signal = signal,
    recommendation = recommendation,
    impact = impact,
    stringsAsFactors = FALSE
  )
}

build_action_plan <- function(monthly, groups, quality, audit = data.frame()) {
  plan <- list()
  avg_monthly_import <- mean(monthly$grid_import_kwh)
  highest_month <- monthly[order(monthly$grid_import_kwh, decreasing = TRUE), ][1, ]
  top_group <- groups[order(groups$grid_import_kwh, decreasing = TRUE), ][1, ]
  group_share <- 100 * top_group$grid_import_kwh / max(sum(groups$grid_import_kwh), 1)

  if (!is.na(quality$peak_share_pct) && quality$peak_share_pct >= 40) {
    plan <- append(plan, list(action_row(
      "High",
      paste("Peak load is", percent(quality$peak_share_pct, 1), "of consumption"),
      "Move flexible loads such as EV charging, dishwashers, and laundry away from peak windows.",
      "Cuts exposure to the most expensive usage band."
    )))
  }

  if (!is.na(quality$solar_export_pct) && quality$solar_export_pct >= 18) {
    plan <- append(plan, list(action_row(
      "Medium",
      paste("Solar export is", percent(quality$solar_export_pct, 1), "of consumption"),
      "Shift daytime devices into solar hours or model a battery/export tariff comparison.",
      "Turns exported generation into avoided grid import."
    )))
  }

  if (highest_month$grid_import_kwh >= avg_monthly_import * 1.25) {
    plan <- append(plan, list(action_row(
      "High",
      paste(highest_month$month, "is", number(highest_month$grid_import_kwh / avg_monthly_import, 1), "x the monthly average"),
      "Inspect seasonal heating/cooling, occupancy, and tariff changes for this month.",
      "Targets the biggest demand spike first."
    )))
  }

  if (group_share >= 35) {
    plan <- append(plan, list(action_row(
      "Medium",
      paste(top_group$neighbourhood, "accounts for", percent(group_share, 1), "of grid import"),
      "Prioritize this group for appliance audits, solar self-consumption checks, or demand response pilots.",
      "Focuses follow-up work where the portfolio signal is strongest."
    )))
  }

  if (nrow(audit) > 0 && any(audit$status %in% c("review", "partial", "clipped", "ignored", "inferred"))) {
    plan <- append(plan, list(action_row(
      "Medium",
      "Import audit found assumptions or cleanup",
      "Review the Data Quality Audit before comparing sites or making cost decisions.",
      "Prevents data-shape issues from becoming false recommendations."
    )))
  }

  if (length(plan) == 0) {
    plan <- list(action_row(
      "Low",
      "No major demand or quality warning crossed the default thresholds",
      "Keep collecting bills and compare this file against the next billing period.",
      "Builds a baseline for trend detection."
    ))
  }

  do.call(rbind, plan)
}

build_demo_action_plan <- function(monthly, efficiency, plans, load_mix) {
  total_import <- sum(monthly$grid_import_kwh)
  total_solar <- sum(monthly$solar_export_kwh)
  best_plan <- plans[order(plans$avg_daily_bill), ][1, ]
  highest_month <- monthly[order(monthly$grid_import_kwh, decreasing = TRUE), ][1, ]
  top_neighbourhood <- load_mix[order(load_mix$estimated_bill, decreasing = TRUE), ][1, ]
  best_household <- efficiency[order(efficiency$efficiency_rank), ][1, ]

  do.call(rbind, list(
    action_row(
      "High",
      paste(best_plan$plan_name, "has the lowest modelled average daily bill"),
      "Use this plan as the first tariff benchmark for households with similar peak-share exposure.",
      "Creates a concrete plan-switching shortlist."
    ),
    action_row(
      "High",
      paste(highest_month$month, "has the highest grid import"),
      "Investigate weather and appliance patterns for the high-demand month before broad retrofits.",
      "Avoids overfitting recommendations to annual averages."
    ),
    action_row(
      "Medium",
      paste(top_neighbourhood$neighbourhood, "has the largest estimated annual bill"),
      "Prioritize this neighbourhood for targeted demand-response outreach.",
      "Directs program effort toward the highest-cost segment."
    ),
    action_row(
      "Medium",
      paste("Solar export offsets", percent(100 * total_solar / max(total_import + total_solar, 1), 1), "of measured energy flow"),
      "Model self-consumption improvements before adding new generation.",
      "Improves economics of existing solar assets."
    ),
    action_row(
      "Low",
      paste("Household", best_household$household_id, "is the current efficiency benchmark"),
      "Use this profile as the comparison target for higher-use households.",
      "Turns the best performer into an internal benchmark."
    )
  ))
}

plot_monthly_usage <- function(monthly, path) {
  png(path, width = 1100, height = 720, res = 130)
  old_par <- par(mar = c(5, 5, 4, 5) + 0.1)
  on.exit({
    par(old_par)
    dev.off()
  })

  x <- seq_len(nrow(monthly))
  plot(
    x,
    monthly$grid_import_kwh,
    type = "b",
    pch = 19,
    lwd = 3,
    col = "#2563eb",
    xaxt = "n",
    xlab = "",
    ylab = "Grid import (kWh)",
    main = "Monthly Grid Import and Solar Export"
  )
  lines(x, monthly$solar_export_kwh, type = "b", pch = 17, lwd = 3, col = "#f97316")
  axis(1, at = x, labels = monthly$month, las = 2)
  grid(col = "#d9d9d9")
  legend(
    "topright",
    legend = c("Grid import", "Solar export"),
    col = c("#2563eb", "#f97316"),
    pch = c(19, 17),
    lwd = 3,
    bty = "n"
  )
}

plot_plan_comparison <- function(plans, path) {
  png(path, width = 1000, height = 700, res = 130)
  old_par <- par(mar = c(7, 5, 4, 2) + 0.1)
  on.exit({
    par(old_par)
    dev.off()
  })

  bars <- barplot(
    plans$avg_daily_bill,
    names.arg = plans$plan_name,
    col = c("#10b981", "#2563eb", "#8b5cf6"),
    border = NA,
    las = 2,
    ylab = "Average daily bill",
    main = "Average Daily Bill by Energy Plan"
  )
  text(
    bars,
    plans$avg_daily_bill,
    labels = money(plans$avg_daily_bill),
    pos = 3,
    cex = 0.9
  )
  grid(nx = NA, ny = NULL, col = "#d9d9d9")
}

plot_load_mix <- function(load_mix, path) {
  png(path, width = 1100, height = 720, res = 130)
  old_par <- par(mar = c(7, 5, 4, 8) + 0.1, xpd = TRUE)
  on.exit({
    par(old_par)
    dev.off()
  })

  mix <- t(as.matrix(load_mix[, c("peak_kwh", "shoulder_kwh", "offpeak_kwh", "solar_export_kwh")]))
  barplot(
    mix,
    names.arg = load_mix$neighbourhood,
    col = c("#ef4444", "#f59e0b", "#2563eb", "#10b981"),
    border = NA,
    las = 2,
    ylab = "Annual kWh",
    main = "Neighbourhood Load Mix"
  )
  legend(
    "topright",
    inset = c(-0.26, 0),
    legend = c("Peak", "Shoulder", "Off-peak", "Solar export"),
    fill = c("#ef4444", "#f59e0b", "#2563eb", "#10b981"),
    bty = "n"
  )
  grid(nx = NA, ny = NULL, col = "#d9d9d9")
}

plot_household_efficiency <- function(efficiency, path) {
  png(path, width = 1050, height = 720, res = 130)
  old_par <- par(mar = c(5, 5, 4, 2) + 0.1)
  on.exit({
    par(old_par)
    dev.off()
  })

  has_solar <- efficiency$solar_kw > 0
  point_sizes <- 1.1 + efficiency$residents * 0.12

  plot(
    efficiency$kwh_per_resident,
    efficiency$annual_bill_per_resident,
    pch = 21,
    bg = ifelse(has_solar, "#10b981", "#f59e0b"),
    col = "#111827",
    cex = point_sizes,
    xlab = "Annual kWh per resident",
    ylab = "Annual bill per resident",
    main = "Household Efficiency"
  )
  grid(col = "#d9d9d9")
  legend(
    "topright",
    legend = c("Solar", "No solar"),
    pt.bg = c("#10b981", "#f59e0b"),
    pch = 21,
    bty = "n"
  )
}

plot_user_load_mix <- function(load_mix, path) {
  png(path, width = 900, height = 650, res = 130)
  old_par <- par(mar = c(6, 5, 4, 2) + 0.1)
  on.exit({
    par(old_par)
    dev.off()
  })

  barplot(
    load_mix$kwh,
    names.arg = load_mix$load_type,
    col = c("#ef4444", "#f59e0b", "#2563eb", "#10b981"),
    border = NA,
    las = 2,
    ylab = "kWh",
    main = "Load Mix"
  )
  grid(nx = NA, ny = NULL, col = "#d9d9d9")
}

plot_user_anomalies <- function(anomalies, path) {
  png(path, width = 1000, height = 650, res = 130)
  old_par <- par(mar = c(7, 5, 4, 2) + 0.1)
  on.exit({
    par(old_par)
    dev.off()
  })

  if (nrow(anomalies) == 0) {
    plot.new()
    text(0.5, 0.5, "No unusual usage days detected.", cex = 1.2)
    return(invisible(NULL))
  }

  labels <- paste(anomalies$day, anomalies$anomaly_type, sep = "\n")
  colors <- ifelse(anomalies$anomaly_type == "high_spike", "#ef4444", "#2563eb")
  bars <- barplot(
    anomalies$grid_import_kwh,
    names.arg = labels,
    col = colors,
    border = NA,
    las = 2,
    ylab = "Grid import (kWh)",
    main = "Unusual Usage Days"
  )
  text(
    bars,
    anomalies$grid_import_kwh,
    labels = paste0(anomalies$pct_of_average, "%"),
    pos = 3,
    cex = 0.8
  )
  grid(nx = NA, ny = NULL, col = "#d9d9d9")
}

plot_user_group_summary <- function(groups, path) {
  png(path, width = 1000, height = 650, res = 130)
  old_par <- par(mar = c(7, 5, 4, 2) + 0.1)
  on.exit({
    par(old_par)
    dev.off()
  })

  barplot(
    groups$grid_import_kwh,
    names.arg = groups$neighbourhood,
    col = "#2563eb",
    border = NA,
    las = 2,
    ylab = "Grid import (kWh)",
    main = "Grid Import by Group"
  )
  grid(nx = NA, ny = NULL, col = "#d9d9d9")
}

render_recommendation_cards <- function(recommendations) {
  if (nrow(recommendations) == 0) {
    return("<p>No major savings opportunities were flagged for this dataset.</p>")
  }

  cards <- apply(recommendations, 1, function(row) {
    paste0(
      "<li><strong>", html_escape(row[["opportunity"]]), "</strong> ",
      html_escape(row[["detail"]]), " <span class=\"impact impact-",
      html_escape(tolower(row[["potential_impact"]])), "\">",
      html_escape(row[["potential_impact"]]), " impact</span></li>"
    )
  })

  paste0("<ul class=\"insight-list\">", paste(cards, collapse = ""), "</ul>")
}

write_uploaded_report <- function(monthly, groups, load_mix, quality, audit, anomalies, recommendations, action_plan, path) {
  total_bill <- if (all(is.na(monthly$estimated_bill))) {
    NA_real_
  } else {
    sum(monthly$estimated_bill, na.rm = TRUE)
  }
  highest_month <- monthly[order(monthly$grid_import_kwh, decreasing = TRUE), ][1, ]
  top_group <- groups[order(groups$grid_import_kwh, decreasing = TRUE), ][1, ]

  html <- paste0(
    "<!doctype html>
<html lang=\"en\">
<head>
<meta charset=\"utf-8\">
<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>", APP_TITLE, "</title>
<link rel=\"stylesheet\" href=\"assets/studio.css\">
</head>
<body>
<header>
<h1>", APP_TITLE, "</h1>
<p class=\"lede\">Personal energy analysis generated from your uploaded CSV.</p>
</header>
<main>
<section class=\"metrics\">
<div class=\"metric\"><span>Records</span><strong>", quality$records, "</strong></div>
<div class=\"metric\"><span>Days covered</span><strong>", quality$days, "</strong></div>
<div class=\"metric\"><span>Grid import</span><strong>", number(quality$grid_import_kwh, 1), " kWh</strong></div>
<div class=\"metric\"><span>Solar export</span><strong>", number(quality$solar_export_kwh, 1), " kWh</strong></div>
<div class=\"metric\"><span>Estimated cost</span><strong>", ifelse(is.na(total_bill), "Not supplied", money(total_bill)), "</strong></div>
</section>

<section class=\"report-section\">
<h2>Key Signals</h2>
<ul class=\"insight-list\">
<li>Highest grid import month: ", html_escape(highest_month$month), " at ", number(highest_month$grid_import_kwh, 1), " kWh.</li>
<li>Top grid import group: ", html_escape(top_group$neighbourhood), " at ", number(top_group$grid_import_kwh, 1), " kWh.</li>
<li>Solar exports equal ", percent(quality$solar_export_pct, 1), " of recorded consumption.</li>
<li>Peak usage is ", percent(quality$peak_share_pct, 1), " of recorded consumption.</li>
</ul>
</section>

<section class=\"report-section\">
<h2>Action Plan</h2>
<p>Ranked follow-up ideas generated from the strongest demand, cost, solar, and data-quality signals.</p>
",
    data_frame_to_html(action_plan, 8),
    "
</section>

<section class=\"report-section\">
<h2>Data Quality Audit</h2>
<p>The import step records assumptions and guardrails before the CSV reaches SQLite, so silent cleanup stays visible.</p>
",
    data_frame_to_html(audit, 12),
    "
</section>

<section class=\"report-section\">
<h2>Monthly Demand</h2>
<div class=\"figure\"><img src=\"figures/user_monthly_usage.png\" alt=\"Monthly grid import and solar export chart\"></div>
",
    data_frame_to_html(monthly, 12),
    "
</section>

<section class=\"report-section\">
<h2>Load Mix</h2>
<div class=\"figure\"><img src=\"figures/user_load_mix.png\" alt=\"Load mix chart\"></div>
",
    data_frame_to_html(load_mix, 8),
    "
</section>

<section class=\"report-section\">
<h2>Groups</h2>
<div class=\"figure\"><img src=\"figures/user_group_summary.png\" alt=\"Grid import by group chart\"></div>
",
    data_frame_to_html(groups, 10),
    "
</section>

<section class=\"report-section\">
<h2>Unusual Days</h2>
<div class=\"figure\"><img src=\"figures/user_anomalies.png\" alt=\"Unusual usage days chart\"></div>
",
    data_frame_to_html(anomalies, 10),
    "
</section>

<section class=\"report-section\">
<h2>Savings Opportunities</h2>
",
    render_recommendation_cards(recommendations),
    "
</section>
</main>
</body>
</html>"
  )

  writeLines(html, path)
  message("Wrote custom report: ", path)
}

write_report <- function(monthly, efficiency, plans, load_mix, action_plan, path) {
  total_import <- sum(monthly$grid_import_kwh)
  total_solar <- sum(monthly$solar_export_kwh)
  total_bill <- sum(monthly$estimated_bill)
  best_household <- efficiency[order(efficiency$efficiency_rank), ][1, ]
  best_plan <- plans[order(plans$avg_daily_bill), ][1, ]
  top_neighbourhood <- load_mix[order(load_mix$estimated_bill, decreasing = TRUE), ][1, ]

  html <- paste0(
    "<!doctype html>
<html lang=\"en\">
<head>
<meta charset=\"utf-8\">
<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>", APP_TITLE, "</title>
<link rel=\"stylesheet\" href=\"assets/studio.css\">
</head>
<body>
<header>
<h1>", APP_TITLE, "</h1>
<p class=\"lede\">Upload energy data, review clear charts, and spot cost and demand patterns without turning the page into a spreadsheet cave.</p>
</header>
<main>
<section class=\"studio-panel\" id=\"upload-studio\">
<div>
<p class=\"eyebrow\">Personal workspace</p>
<h2>Analyse Your CSV</h2>
<p>Use a billing or meter file with a date column and kWh columns. Optional group, solar, and cost columns unlock richer comparisons.</p>
</div>
<div class=\"upload-controls\">
<label class=\"file-picker\" for=\"energy-csv\">Choose CSV<input id=\"energy-csv\" type=\"file\" accept=\".csv,text/csv\"></label>
<button id=\"load-sample\" type=\"button\">Try Sample</button>
<button id=\"export-analysis\" type=\"button\" disabled>Export JSON</button>
<button id=\"theme-toggle\" type=\"button\" aria-pressed=\"false\">Dark mode</button>
<a class=\"template-link\" href=\"../data/sample_energy_upload.csv\">Template</a>
</div>
<div class=\"status\" id=\"upload-status\">Waiting for data.</div>
</section>

<section class=\"report-section\" id=\"personal-results\" hidden>
<h2>Personal Analysis</h2>
<div class=\"metrics\" id=\"personal-metrics\"></div>
<h3>Signals</h3>
<ul class=\"insight-list\" id=\"personal-insights\"></ul>
<h3>Action Plan</h3>
<div class=\"action-plan\" id=\"action-plan\"></div>
<div class=\"results-grid\">
<div>
<h3>Monthly Demand</h3>
<div class=\"chart\" id=\"monthly-chart\"></div>
</div>
<div>
<h3>Cost</h3>
<div class=\"chart\" id=\"cost-chart\"></div>
</div>
</div>
<h3>Load Mix</h3>
<div class=\"chart\" id=\"mix-chart\"></div>
<h3>Monthly Table</h3>
<div id=\"monthly-table\"></div>
<h3>Group Table</h3>
<div id=\"group-table\"></div>
<h3>Unusual Days</h3>
<div class=\"chart\" id=\"anomaly-chart\"></div>
<div id=\"anomaly-table\"></div>
<h3>Savings Opportunities</h3>
<ul class=\"insight-list\" id=\"recommendation-list\"></ul>
</section>

<h2 class=\"demo-heading\">Demo Portfolio</h2>
<section class=\"metrics\">
<div class=\"metric\"><span>Annual grid import</span><strong>", number(total_import, 1), " kWh</strong></div>
<div class=\"metric\"><span>Solar exported</span><strong>", number(total_solar, 1), " kWh</strong></div>
<div class=\"metric\"><span>Estimated bills</span><strong>", money(total_bill), "</strong></div>
<div class=\"metric\"><span>Lowest average plan</span><strong>", html_escape(best_plan$plan_name), "</strong></div>
</section>

<h2>Monthly Demand</h2>
<p>Grid imports rise in hotter and colder months, while solar export peaks through the modeled summer profile.</p>
<div class=\"figure\"><img src=\"figures/monthly_usage.png\" alt=\"Monthly grid import and solar export chart\"></div>
",
    data_frame_to_html(monthly, 12),
    "
<h2>Recommended Actions</h2>
<p>These ranked follow-ups turn the demo portfolio into a practical audit queue.</p>
",
    data_frame_to_html(action_plan, 8),
    "
<h2>Plan Comparison</h2>
<p>", html_escape(best_plan$plan_name), " has the lowest average daily bill in this synthetic portfolio. The comparison also tracks peak-share exposure and solar export share by plan.</p>
<div class=\"figure\"><img src=\"figures/plan_comparison.png\" alt=\"Average daily bill by plan chart\"></div>
",
    data_frame_to_html(plans, 8),
    "
<h2>Neighbourhood Load Mix</h2>
<p>", html_escape(top_neighbourhood$neighbourhood), " has the highest estimated annual bill in the model, making it a useful candidate for demand response or solar export programs.</p>
<div class=\"figure\"><img src=\"figures/neighbourhood_load_mix.png\" alt=\"Neighbourhood load mix chart\"></div>
",
    data_frame_to_html(load_mix, 8),
    "
<h2>Household Efficiency</h2>
<p>The top-ranked household is #", best_household$household_id, " in ", html_escape(best_household$neighbourhood), ", with ", number(best_household$kwh_per_resident, 1), " kWh per resident.</p>
<div class=\"figure\"><img src=\"figures/household_efficiency.png\" alt=\"Household efficiency scatter plot\"></div>
",
    data_frame_to_html(efficiency, 10),
    "
</main>
<script src=\"assets/studio.js\"></script>
</body>
</html>"
  )

  writeLines(html, path)
  message("Wrote report: ", path)
}

run_custom_analysis <- function(root, sqlite, input_path, output_path) {
  input_path <- if (grepl("^/", input_path)) {
    input_path
  } else {
    file.path(root, input_path)
  }
  input_path <- normalizePath(input_path, mustWork = TRUE)

  output_path <- if (is.null(output_path)) {
    file.path(root, "output", "custom-report.html")
  } else if (grepl("^/", output_path)) {
    output_path
  } else {
    file.path(root, output_path)
  }

  data_dir <- file.path(root, "data")
  output_dir <- dirname(output_path)
  table_dir <- file.path(output_dir, "tables")
  figure_dir <- file.path(output_dir, "figures")
  db_path <- file.path(data_dir, "user_energy.sqlite")
  normalised_csv <- file.path(data_dir, "user_readings_normalized.csv")

  dir.create(data_dir, recursive = TRUE, showWarnings = FALSE)
  dir.create(output_dir, recursive = TRUE, showWarnings = FALSE)
  dir.create(table_dir, recursive = TRUE, showWarnings = FALSE)
  dir.create(figure_dir, recursive = TRUE, showWarnings = FALSE)
  copy_report_assets(root, output_dir)

  if (file.exists(db_path)) {
    unlink(db_path)
  }

  normalised <- normalise_user_csv(input_path)
  audit <- attr(normalised, "audit")
  if (is.null(audit)) {
    audit <- data.frame()
  }
  write.csv(normalised, normalised_csv, row.names = FALSE, na = "")
  message("Normalised input rows: ", nrow(normalised))

  execute_sql_file(sqlite, db_path, file.path(root, "sql", "user_upload_schema.sql"))
  import_csv_to_table(sqlite, db_path, normalised_csv, "user_readings")

  query_files <- c(
    user_monthly_usage = file.path(root, "sql", "queries", "user_monthly_usage.sql"),
    user_group_summary = file.path(root, "sql", "queries", "user_group_summary.sql"),
    user_load_mix = file.path(root, "sql", "queries", "user_load_mix.sql"),
    user_quality = file.path(root, "sql", "queries", "user_quality.sql"),
    user_anomalies = file.path(root, "sql", "queries", "user_anomalies.sql"),
    user_savings_opportunities = file.path(root, "sql", "queries", "user_savings_opportunities.sql")
  )

  tables <- lapply(query_files, function(path) query_to_frame(sqlite, db_path, path))
  action_plan <- build_action_plan(
    monthly = tables$user_monthly_usage,
    groups = tables$user_group_summary,
    quality = tables$user_quality[1, ],
    audit = audit
  )

  for (name in names(tables)) {
    write_table(tables[[name]], file.path(table_dir, paste0(name, ".csv")))
  }
  write_table(audit, file.path(table_dir, "user_input_audit.csv"))
  write_table(action_plan, file.path(table_dir, "user_action_plan.csv"))

  plot_monthly_usage(tables$user_monthly_usage, file.path(figure_dir, "user_monthly_usage.png"))
  plot_user_group_summary(tables$user_group_summary, file.path(figure_dir, "user_group_summary.png"))
  plot_user_load_mix(tables$user_load_mix, file.path(figure_dir, "user_load_mix.png"))
  plot_user_anomalies(tables$user_anomalies, file.path(figure_dir, "user_anomalies.png"))

  write_uploaded_report(
    monthly = tables$user_monthly_usage,
    groups = tables$user_group_summary,
    load_mix = tables$user_load_mix,
    quality = tables$user_quality[1, ],
    audit = audit,
    anomalies = tables$user_anomalies,
    recommendations = tables$user_savings_opportunities,
    action_plan = action_plan,
    path = output_path
  )

  message("Done. Open ", output_path, " to view the report.")
}

main <- function() {
  options <- parse_cli_args()
  root <- get_project_root()
  sqlite <- Sys.which("sqlite3")

  if (sqlite == "") {
    stop("sqlite3 was not found on PATH. Install SQLite and rerun this script.", call. = FALSE)
  }

  if (!is.null(options$input)) {
    run_custom_analysis(root, sqlite, options$input, options$output)
    return(invisible(NULL))
  }

  data_dir <- file.path(root, "data")
  table_dir <- file.path(root, "output", "tables")
  figure_dir <- file.path(root, "output", "figures")
  db_path <- file.path(data_dir, "energy_insights.sqlite")

  dir.create(data_dir, recursive = TRUE, showWarnings = FALSE)
  dir.create(table_dir, recursive = TRUE, showWarnings = FALSE)
  dir.create(figure_dir, recursive = TRUE, showWarnings = FALSE)
  copy_report_assets(root, file.path(root, "output"))

  if (file.exists(db_path)) {
    unlink(db_path)
  }

  execute_sql_file(sqlite, db_path, file.path(root, "sql", "schema.sql"))
  execute_sql_file(sqlite, db_path, file.path(root, "sql", "seed.sql"))

  query_files <- c(
    monthly_usage = file.path(root, "sql", "queries", "monthly_usage.sql"),
    household_efficiency = file.path(root, "sql", "queries", "household_efficiency.sql"),
    plan_comparison = file.path(root, "sql", "queries", "plan_comparison.sql"),
    neighbourhood_load_mix = file.path(root, "sql", "queries", "neighbourhood_load_mix.sql")
  )

  tables <- lapply(query_files, function(path) query_to_frame(sqlite, db_path, path))
  action_plan <- build_demo_action_plan(
    monthly = tables$monthly_usage,
    efficiency = tables$household_efficiency,
    plans = tables$plan_comparison,
    load_mix = tables$neighbourhood_load_mix
  )

  for (name in names(tables)) {
    write_table(tables[[name]], file.path(table_dir, paste0(name, ".csv")))
  }
  write_table(action_plan, file.path(table_dir, "action_plan.csv"))

  plot_monthly_usage(tables$monthly_usage, file.path(figure_dir, "monthly_usage.png"))
  plot_plan_comparison(tables$plan_comparison, file.path(figure_dir, "plan_comparison.png"))
  plot_load_mix(tables$neighbourhood_load_mix, file.path(figure_dir, "neighbourhood_load_mix.png"))
  plot_household_efficiency(tables$household_efficiency, file.path(figure_dir, "household_efficiency.png"))

  write_report(
    monthly = tables$monthly_usage,
    efficiency = tables$household_efficiency,
    plans = tables$plan_comparison,
    load_mix = tables$neighbourhood_load_mix,
    action_plan = action_plan,
    path = file.path(root, "output", "report.html")
  )
  publish_index(file.path(root, "output", "report.html"))

  message("Done. Open output/report.html to view the report.")
}

main()
