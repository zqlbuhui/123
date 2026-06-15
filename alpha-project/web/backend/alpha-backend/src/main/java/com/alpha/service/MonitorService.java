package com.alpha.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import jakarta.annotation.PostConstruct;
import java.io.*;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;

/**
 * 系统监控服务 — 读取黑名单、缓存、检查点、漏斗、OOS 队列等
 */
@Service
public class MonitorService {

    private final ObjectMapper mapper = new ObjectMapper();

    @Value("${alpha.blacklist-path}")
    private String blacklistPath;

    @Value("${alpha.fields-cache-path}")
    private String fieldsCachePath;

    @Value("${alpha.sim-cache-path}")
    private String simCachePath;

    @Value("${alpha.checkpoint-path}")
    private String checkpointPath;

    @Value("${alpha.funnel-csv}")
    private String funnelCsvPath;

    @Value("${alpha.pending-oos-path}")
    private String pendingOosPath;

    // ── JSON 文件读取 ──

    private <T> T loadJson(String path, TypeReference<T> typeRef, T defaultVal) {
        try {
            File file = new File(path);
            if (file.exists()) {
                return mapper.readValue(file, typeRef);
            }
        } catch (IOException ignored) {}
        return defaultVal;
    }

    /**
     * 字段黑名单
     */
    public List<Map<String, Object>> getBlacklist() {
        Object raw = loadJson(blacklistPath, new TypeReference<>() {}, new Object());
        List<Map<String, Object>> result = new ArrayList<>();

        if (raw instanceof Map) {
            @SuppressWarnings("unchecked")
            Map<String, Object> map = (Map<String, Object>) raw;
            for (Map.Entry<String, Object> entry : map.entrySet()) {
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("field", entry.getKey());
                item.put("count", entry.getValue());
                result.add(item);
            }
            result.sort((a, b) -> {
                Number av = (Number) a.getOrDefault("count", 0);
                Number bv = (Number) b.getOrDefault("count", 0);
                return Integer.compare(bv.intValue(), av.intValue());
            });
        } else if (raw instanceof List) {
            @SuppressWarnings("unchecked")
            List<String> list = (List<String>) raw;
            for (String f : list) {
                result.add(Map.of("field", f, "count", 1));
            }
        }
        return result;
    }

    /**
     * 模拟缓存统计
     */
    public Map<String, Object> getSimCacheStats() {
        Map<String, Object> cache = loadJson(simCachePath, new TypeReference<>() {}, Collections.emptyMap());
        Map<Double, Integer> sharpeDist = new TreeMap<>();

        for (Object val : cache.values()) {
            if (val instanceof Map) {
                @SuppressWarnings("unchecked")
                Map<String, Object> entry = (Map<String, Object>) val;
                Object s = entry.get("sharpe");
                if (s instanceof Number) {
                    double bucket = Math.round(((Number) s).doubleValue() * 4) / 4.0;
                    sharpeDist.merge(bucket, 1, Integer::sum);
                }
            }
        }

        List<String> labels = new ArrayList<>();
        List<Integer> data = new ArrayList<>();
        for (Map.Entry<Double, Integer> e : sharpeDist.entrySet()) {
            labels.add(String.format("%.2f", e.getKey()));
            data.add(e.getValue());
        }

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("total", cache.size());
        result.put("sharpe_labels", labels);
        result.put("sharpe_data", data);
        return result;
    }

    /**
     * 检查点数据
     */
    public Map<String, Object> getCheckpoint() {
        return loadJson(checkpointPath, new TypeReference<>() {}, Collections.emptyMap());
    }

    /**
     * 字段缓存统计
     */
    public Map<String, Object> getFieldsCacheStats() {
        Map<String, Object> fc = loadJson(fieldsCachePath, new TypeReference<>() {}, Collections.emptyMap());
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("total", fc.get("total_fields"));
        result.put("api_total", fc.get("api_total_count"));
        result.put("saved_at", fc.get("saved_at"));

        Object grouped = fc.get("fields_grouped");
        if (grouped instanceof Map) {
            @SuppressWarnings("unchecked")
            Map<String, Object> g = (Map<String, Object>) grouped;
            Map<String, Integer> catCounts = new LinkedHashMap<>();
            for (Map.Entry<String, Object> e : g.entrySet()) {
                if (e.getValue() instanceof List) {
                    catCounts.put(e.getKey(), ((List<?>) e.getValue()).size());
                }
            }
            result.put("categories", catCounts);
        }
        return result;
    }

    /**
     * 漏斗 CSV 数据
     */
    public Map<String, Object> getFunnelData() {
        List<Map<String, String>> rows = new ArrayList<>();
        Map<String, Integer> trackCounts = new TreeMap<>();
        Map<String, List<Double>> sharpeByTrack = new TreeMap<>();

        try {
            Path path = Path.of(funnelCsvPath);
            if (Files.exists(path)) {
                List<String> lines = Files.readAllLines(path);
                if (!lines.isEmpty()) {
                    String[] headers = lines.get(0).split(",");
                    for (int i = 1; i < Math.min(lines.size(), 501); i++) {
                        String[] vals = lines.get(i).split(",", -1);
                        Map<String, String> row = new LinkedHashMap<>();
                        for (int j = 0; j < Math.min(headers.length, vals.length); j++) {
                            row.put(headers[j].trim(), vals[j].trim());
                        }
                        rows.add(row);

                        String track = row.getOrDefault("track", "unknown");
                        trackCounts.merge(track, 1, Integer::sum);
                        try {
                            double s = Double.parseDouble(row.getOrDefault("sharpe", "0"));
                            sharpeByTrack.computeIfAbsent(track, k -> new ArrayList<>()).add(s);
                        } catch (NumberFormatException ignored) {}
                    }
                }
            }
        } catch (IOException ignored) {}

        List<Map<String, Object>> trackStats = new ArrayList<>();
        trackCounts.entrySet().stream()
                .sorted(Map.Entry.<String, Integer>comparingByValue().reversed())
                .forEach(e -> {
                    Map<String, Object> ts = new LinkedHashMap<>();
                    ts.put("track", e.getKey());
                    ts.put("count", e.getValue());
                    List<Double> scores = sharpeByTrack.getOrDefault(e.getKey(), Collections.emptyList());
                    double avg = scores.isEmpty() ? 0 : scores.stream().mapToDouble(d -> d).average().orElse(0);
                    ts.put("avg_sharpe", Math.round(avg * 10000.0) / 10000.0);
                    trackStats.add(ts);
                });

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("total", rows.size());
        result.put("track_stats", trackStats);
        result.put("rows", rows.size() > 100 ? rows.subList(0, 100) : rows);
        return result;
    }

    /**
     * OOS 待验证队列
     */
    public Object getPendingOos() {
        return loadJson(pendingOosPath, new TypeReference<>() {}, Collections.emptyList());
    }

    /**
     * 模拟缓存完整数据
     */
    public List<Map<String, Object>> getSimCache() {
        Map<String, Object> cache = loadJson(simCachePath, new TypeReference<>() {}, Collections.emptyMap());
        List<Map<String, Object>> result = new ArrayList<>();

        for (Map.Entry<String, Object> entry : cache.entrySet()) {
            if (entry.getValue() instanceof Map) {
                @SuppressWarnings("unchecked")
                Map<String, Object> info = (Map<String, Object>) entry.getValue();
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("cache_key", entry.getKey().length() > 120
                        ? entry.getKey().substring(0, 120) : entry.getKey());
                item.put("alpha_id", info.get("alpha_id"));
                item.put("sharpe", info.get("sharpe"));
                item.put("fitness", info.get("fitness"));
                item.put("turnover", info.get("turnover"));
                item.put("margin", info.get("margin"));
                item.put("os_sharpe", info.get("os_sharpe"));
                item.put("os_fitness", info.get("os_fitness"));
                item.put("cached_at", info.get("cached_at"));
                result.add(item);
            }
        }

        result.sort((a, b) -> {
            Number sa = (Number) a.getOrDefault("sharpe", 0);
            Number sb = (Number) b.getOrDefault("sharpe", 0);
            return Double.compare(sb.doubleValue(), sa.doubleValue());
        });
        return result;
    }
}
