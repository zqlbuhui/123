package com.alpha.service;

import org.springframework.stereotype.Service;

import java.util.*;

/**
 * 表达式验证服务 — 从 5.23.py 提炼的轻量级验证规则
 */
@Service
public class ValidateService {

    // 合法函数名 → 参数数量（null = 可变参数）
    private static final Map<String, Integer> KNOWN_FUNCS = Map.ofEntries(
            Map.entry("rank", 1), Map.entry("zscore", 1), Map.entry("normalize", 1),
            Map.entry("log", 1), Map.entry("abs", 1), Map.entry("sign", 1),
            Map.entry("negate", 1), Map.entry("sqrt", 1), Map.entry("not", 1),
            Map.entry("ts_mean", 2), Map.entry("ts_std_dev", 2), Map.entry("ts_zscore", 2),
            Map.entry("ts_delta", 2), Map.entry("ts_rank", 2), Map.entry("ts_sum", 2),
            Map.entry("ts_product", 2), Map.entry("ts_max", 2), Map.entry("ts_min", 2),
            Map.entry("ts_corr", 3), Map.entry("ts_covariance", 3),
            Map.entry("ts_delay", 2), Map.entry("ts_decay_linear", 2),
            Map.entry("ts_arg_max", 2), Map.entry("ts_arg_min", 2),
            Map.entry("ts_count_positive", 2), Map.entry("ts_count_neg", 2),
            Map.entry("add", 2), Map.entry("subtract", 2), Map.entry("multiply", 2),
            Map.entry("divide", 2), Map.entry("max", 2), Map.entry("min", 2),
            Map.entry("signed_power", 2), Map.entry("pow", 2),
            Map.entry("greater", 2), Map.entry("less", 2), Map.entry("equal", 2),
            Map.entry("not_equal", 2),
            Map.entry("group_neutralize", 2), Map.entry("group_mean", 2),
            Map.entry("group_rank", 2), Map.entry("group_scale", 2),
            Map.entry("group_zscore", 2),
            Map.entry("if_else", 3)
    );

    // 可变参数函数
    private static final Set<String> VARARG_FUNCS = Set.of("trade_when");

    // 禁用函数
    private static final Set<String> BANNED_FUNCS = Set.of(
            "ts_ir", "ts_skewness", "ts_kurtosis", "group_vector_neut", "vector_neut"
    );

    /**
     * 验证表达式
     */
    public Map<String, Object> validate(String expr) {
        List<String> errors = new ArrayList<>();
        List<String> warnings = new ArrayList<>();

        if (expr == null || expr.isBlank()) {
            errors.add("表达式为空");
            return result(false, errors, warnings);
        }

        expr = expr.trim();

        // 1. 括号匹配
        int depth = 0;
        for (char ch : expr.toCharArray()) {
            if (ch == '(') depth++;
            else if (ch == ')') depth--;
            if (depth < 0) {
                errors.add("括号不匹配：多余的右括号 ')'");
                return result(false, errors, warnings);
            }
        }
        if (depth > 0) {
            errors.add("括号不匹配：缺少 " + depth + " 个右括号 ')'");
            return result(false, errors, warnings);
        }

        // 2. Tokenize 并检查
        List<String[]> tokens = tokenize(expr);
        if (tokens.isEmpty()) {
            errors.add("表达式为空");
            return result(false, errors, warnings);
        }

        for (int i = 0; i < tokens.size(); i++) {
            String ttype = tokens.get(i)[0];
            String tval = tokens.get(i)[1];

            if ("FUNC".equals(ttype)) {
                // 禁用函数
                if (BANNED_FUNCS.contains(tval)) {
                    errors.add("禁用函数: " + tval + "（已知问题函数，已被移除）");
                }
                // 未知函数
                else if (!KNOWN_FUNCS.containsKey(tval) && !VARARG_FUNCS.contains(tval)) {
                    warnings.add("未知函数: " + tval + "（可能合法但不在标准列表中）");
                }
                // 参数数量检查
                else if (KNOWN_FUNCS.containsKey(tval)) {
                    Integer expected = KNOWN_FUNCS.get(tval);
                    int actual = countArgs(tokens, i);
                    if (actual >= 0 && actual != expected) {
                        errors.add("函数 " + tval + " 参数数量错误：期望 " + expected + " 个，实际 " + actual + " 个");
                    }
                }
            }
        }

        return result(errors.isEmpty(), errors, warnings);
    }

    /**
     * 计算函数参数数量
     */
    private int countArgs(List<String[]> tokens, int funcIdx) {
        int j = funcIdx + 1;
        if (j >= tokens.size() || !"(".equals(tokens.get(j)[1])) return -1;

        int parenDepth = 1;
        int argCount = 1;
        j++;
        while (j < tokens.size() && parenDepth > 0) {
            String v = tokens.get(j)[1];
            if ("(".equals(v)) parenDepth++;
            else if (")".equals(v)) parenDepth--;
            else if (",".equals(v) && parenDepth == 1) argCount++;
            j++;
        }
        return parenDepth == 0 ? argCount : -1;
    }

    /**
     * 简单 tokenizer
     */
    private List<String[]> tokenize(String expr) {
        List<String[]> tokens = new ArrayList<>();
        int i = 0, n = expr.length();
        while (i < n) {
            char c = expr.charAt(i);
            if (c == ' ' || c == '\t' || c == '\r' || c == '\n') {
                i++;
            } else if (c == '(') {
                tokens.add(new String[]{"LPAREN", "("}); i++;
            } else if (c == ')') {
                tokens.add(new String[]{"RPAREN", ")"}); i++;
            } else if (c == ',') {
                tokens.add(new String[]{"COMMA", ","}); i++;
            } else if (c == '-' || (c >= '0' && c <= '9') || c == '.') {
                int j = i;
                if (c == '-') i++;
                while (i < n && (Character.isDigit(expr.charAt(i)) || expr.charAt(i) == '.')) i++;
                tokens.add(new String[]{"NUMBER", expr.substring(j, i)});
            } else if (Character.isLetter(c) || c == '_') {
                int j = i;
                while (i < n && (Character.isLetterOrDigit(expr.charAt(i)) || expr.charAt(i) == '_')) i++;
                String word = expr.substring(j, i);
                // 判断是否为函数名（后面跟 '('）
                if (i < n && expr.charAt(i) == '(') {
                    tokens.add(new String[]{"FUNC", word});
                } else {
                    tokens.add(new String[]{"FIELD", word});
                }
            } else {
                i++; // 跳过未知字符
            }
        }
        return tokens;
    }

    private Map<String, Object> result(boolean valid, List<String> errors, List<String> warnings) {
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("valid", valid);
        map.put("errors", errors);
        map.put("warnings", warnings);
        return map;
    }
}
