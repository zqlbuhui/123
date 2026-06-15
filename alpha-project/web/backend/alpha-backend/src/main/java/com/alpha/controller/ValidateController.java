package com.alpha.controller;

import com.alpha.service.ValidateService;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 表达式验证 API
 */
@RestController
@RequestMapping("/api")
public class ValidateController {

    private final ValidateService service;

    public ValidateController(ValidateService service) {
        this.service = service;
    }

    @PostMapping("/validate-expression")
    public Map<String, Object> validate(@RequestBody Map<String, String> body) {
        String expression = body.getOrDefault("expression", "").trim();
        return service.validate(expression);
    }
}
