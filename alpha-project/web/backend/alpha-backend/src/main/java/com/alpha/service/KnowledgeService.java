package com.alpha.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import jakarta.annotation.PostConstruct;
import java.io.File;
import java.io.IOException;
import java.util.*;

/**
 * 知识库服务 — 读取 UCB 知识库 JSON
 */
@Service
public class KnowledgeService {

    private final ObjectMapper mapper = new ObjectMapper();

    @Value("${alpha.kb-path}")
    private String kbPath;

    private Map<String, Object> kbData = Collections.emptyMap();

    @PostConstruct
    public void init() {
        reload();
    }

    public void reload() {
        try {
            File file = new File(kbPath);
            if (file.exists()) {
                kbData = mapper.readValue(file, new TypeReference<>() {});
            }
        } catch (IOException e) {
            kbData = Collections.emptyMap();
        }
    }

    /**
     * 获取知识库中某个维度的数据（templates, fields, param_combos 等）
     */
    private Map<String, Object> getWeights() {
        Object weights = kbData.get("weights");
        if (weights instanceof Map) {
            @SuppressWarnings("unchecked")
            Map<String, Object> w = (Map<String, Object>) weights;
            return w;
        }
        // 如果没有 weights 包装层，直接返回顶层
        return kbData;
    }

    private List<Map<String, Object>> getEntries(String dimension) {
        Map<String, Object> weights = getWeights();
        Object obj = weights.get(dimension);
        if (!(obj instanceof Map)) return Collections.emptyList();

        @SuppressWarnings("unchecked")
        Map<String, Object> entries = (Map<String, Object>) obj;

        List<Map<String, Object>> result = new ArrayList<>();
        for (Map.Entry<String, Object> entry : entries.entrySet()) {
            if (entry.getValue() instanceof Map) {
                @SuppressWarnings("unchecked")
                Map<String, Object> info = (Map<String, Object>) entry.getValue();
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("name", entry.getKey());
                item.put("score", round(info.get("score")));
                item.put("hits", toLong(info.get("hits")));
                item.put("attempts", toLong(info.get("attempts")));
                if (info.containsKey("last_used")) {
                    item.put("last_used", info.get("last_used"));
                }
                if (info.containsKey("recent_scores")) {
                    item.put("recent_scores", info.get("recent_scores"));
                }
                result.add(item);
            }
        }

        result.sort((a, b) -> Double.compare(
                ((Number) b.getOrDefault("score", 0)).doubleValue(),
                ((Number) a.getOrDefault("score", 0)).doubleValue()));
        return result;
    }

    public List<Map<String, Object>> getTemplates() {
        return getEntries("templates");
    }

    public List<Map<String, Object>> getFields() {
        List<Map<String, Object>> all = getEntries("fields");
        return all.size() > 50 ? all.subList(0, 50) : all;
    }

    public List<Map<String, Object>> getParamCombos() {
        return getEntries("param_combos");
    }

    public List<Map<String, Object>> getCsOps() {
        return getEntries("cs_ops");
    }

    public List<Map<String, Object>> getDays() {
        return getEntries("days");
    }

    public List<Map<String, Object>> getDecays() {
        return getEntries("decays");
    }

    public List<Map<String, Object>> getSubgroups() {
        return getEntries("subgroups");
    }

    // ── 工具方法 ──

    private double round(Object val) {
        if (val instanceof Number) {
            return Math.round(((Number) val).doubleValue() * 10000.0) / 10000.0;
        }
        return 0;
    }

    private long toLong(Object val) {
        if (val instanceof Number) return ((Number) val).longValue();
        return 0;
    }
}
