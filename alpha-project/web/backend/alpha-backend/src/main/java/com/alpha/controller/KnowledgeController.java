package com.alpha.controller;

import com.alpha.service.KnowledgeService;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 知识库 API
 */
@RestController
@RequestMapping("/api/knowledge")
public class KnowledgeController {

    private final KnowledgeService service;

    public KnowledgeController(KnowledgeService service) {
        this.service = service;
    }

    @GetMapping("/templates")
    public List<Map<String, Object>> templates() {
        return service.getTemplates();
    }

    @GetMapping("/fields")
    public List<Map<String, Object>> fields() {
        return service.getFields();
    }

    @GetMapping("/param-combos")
    public List<Map<String, Object>> paramCombos() {
        return service.getParamCombos();
    }

    @GetMapping("/cs-ops")
    public List<Map<String, Object>> csOps() {
        return service.getCsOps();
    }

    @GetMapping("/days")
    public List<Map<String, Object>> days() {
        return service.getDays();
    }

    @GetMapping("/decays")
    public List<Map<String, Object>> decays() {
        return service.getDecays();
    }

    @GetMapping("/subgroups")
    public List<Map<String, Object>> subgroups() {
        return service.getSubgroups();
    }

    /** 手动刷新知识库缓存 */
    @PostMapping("/reload")
    public Map<String, String> reload() {
        service.reload();
        return Map.of("status", "ok");
    }
}
